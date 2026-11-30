"""Durable SQLite runtime for the Harbor Town simulation."""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import math
import sqlite3
import threading
import time
import uuid
import zlib
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Self

import orjson
from filelock import FileLock, Timeout

_TREATMENTS = {"baseline", "food_shortage", "road_closure", "new_shop"}
DEFAULT_DB = Path(__file__).resolve().parents[3] / "data" / "harbor-town.sqlite3"
_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    seed INTEGER NOT NULL,
    scenario_id TEXT NOT NULL,
    treatment TEXT NOT NULL,
    max_ticks INTEGER NOT NULL,
    tick INTEGER NOT NULL,
    status TEXT NOT NULL,
    manifest_json TEXT NOT NULL,
    config_json TEXT,
    config_key TEXT,
    version INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots (
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    tick INTEGER NOT NULL,
    payload BLOB NOT NULL,
    core_digest TEXT NOT NULL,
    PRIMARY KEY (run_id, tick)
);
CREATE TABLE IF NOT EXISTS metrics (
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    tick INTEGER NOT NULL,
    data_json TEXT NOT NULL,
    PRIMARY KEY (run_id, tick)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    cursor INTEGER NOT NULL,
    event_id TEXT NOT NULL,
    tick INTEGER NOT NULL,
    kind TEXT NOT NULL,
    actor TEXT,
    location TEXT,
    summary TEXT NOT NULL,
    data_json TEXT NOT NULL,
    UNIQUE (run_id, cursor),
    UNIQUE (run_id, event_id)
);
CREATE INDEX IF NOT EXISTS events_run_tick ON events(run_id, tick, cursor);
CREATE TABLE IF NOT EXISTS timings (
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    tick INTEGER NOT NULL,
    duration_ms REAL NOT NULL,
    PRIMARY KEY (run_id, tick)
);
CREATE TABLE IF NOT EXISTS stream (
    cursor INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    tick INTEGER NOT NULL,
    kind TEXT NOT NULL,
    data_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS stream_run_cursor ON stream(run_id, cursor);
CREATE TABLE IF NOT EXISTS experiment_batches (
    id TEXT PRIMARY KEY, status TEXT NOT NULL, replicates INTEGER NOT NULL,
    seed INTEGER NOT NULL, treatments_json TEXT NOT NULL, max_ticks INTEGER NOT NULL,
    completed_runs INTEGER NOT NULL DEFAULT 0, total_runs INTEGER NOT NULL,
    next_index INTEGER NOT NULL DEFAULT 0, current_run_id TEXT,
    pairs_json TEXT NOT NULL DEFAULT '[]', error TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS experiment_pairs (
    batch_id TEXT NOT NULL REFERENCES experiment_batches(id) ON DELETE CASCADE,
    treatment TEXT NOT NULL, seed INTEGER NOT NULL,
    baseline_id TEXT NOT NULL UNIQUE, intervention_id TEXT NOT NULL UNIQUE,
    PRIMARY KEY (batch_id, treatment, seed)
);
CREATE INDEX IF NOT EXISTS experiment_batches_created ON experiment_batches(created_at DESC, id DESC);
"""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _parse(value: str) -> Any:
    return json.loads(value)


def _blob(value: dict[str, Any]) -> bytes:
    return zlib.compress(orjson.dumps(value), level=3)


def _unblob(value: bytes) -> dict[str, Any]:
    result = json.loads(zlib.decompress(value).decode("utf-8"))
    if not isinstance(result, dict):
        raise RuntimeError("stored snapshot is not an object")  # noqa: TRY004
    return result


def _validate_limit(limit: int) -> int:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("limit must be a positive integer")
    return limit


class WriterBusy(RuntimeError):
    """Another scheduler owns the database's simulation writer."""


class Runtime:
    """SQLite-backed simulation state and scheduler.

    Each committed simulation hour is represented by one transaction containing
    the new compressed snapshot, metrics, event records, stream notice, and
    timing measurement. SQLite's ``BEGIN IMMEDIATE`` is the process-safe
    single-writer gate for every mutating operation.
    """

    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            resolved = Path(self.db_path).expanduser().resolve()
            if resolved.exists() and resolved.name.lower().startswith("acceptance") and resolved.name.lower().endswith(".sqlite3"):
                raise RuntimeError("existing acceptance databases are immutable and cannot be opened for writing")
            from .operations import validate_existing_database

            validate_existing_database(resolved)
            resolved.parent.mkdir(parents=True, exist_ok=True)
            self.db_path = str(resolved)
        self._lock = threading.RLock()
        self._closed = False
        self._writer_lock = (
            FileLock(f"{Path(self.db_path).resolve()}.writer.lock", thread_local=False)
            if self.db_path != ":memory:" else None
        )
        self._owner: object | None = None
        self._auto_thread: threading.Thread | None = None
        self._auto_run_id: str | None = None
        self._auto_stop = threading.Event()
        self._connection = sqlite3.connect(
            self.db_path,
            timeout=30.0,
            isolation_level=None,
            check_same_thread=False,
        )
        self._connection.row_factory = sqlite3.Row
        self._engine_cache: dict[str, tuple[int, int, Any]] = {}
        self._connection.execute("PRAGMA busy_timeout=30000")
        self._connection.execute("PRAGMA foreign_keys=ON")
        if self.db_path != ":memory:":
            self._connection.execute("PRAGMA journal_mode=WAL")
            self._connection.execute("PRAGMA synchronous=NORMAL")
        self._connection.executescript(_SCHEMA)
        from .operations import run_migrations

        run_migrations(self._connection)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._auto_stop.set()
            worker = self._auto_thread
        if worker is not None and worker is not threading.current_thread():
            worker.join()
        with self._lock:
            if self._closed:
                return
            self._connection.close()
            self._closed = True

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("runtime is closed")

    def _claim_writer(self) -> object:
        with self._lock:
            self._ensure_open()
            if self._owner is not None:
                raise WriterBusy("simulation writer is busy")
            if self._writer_lock is not None:
                try:
                    self._writer_lock.acquire(timeout=0)
                except Timeout as exc:
                    raise WriterBusy("simulation writer is busy") from exc
            self._owner = object()
            return self._owner

    def _release_writer(self, owner: object) -> None:
        with self._lock:
            if owner is not self._owner:
                raise RuntimeError("not the simulation writer owner")
            if self._writer_lock is not None:
                self._writer_lock.release()
            self._owner = None

    @contextmanager
    def _tx(self, owner: object | None = None):
        with self._lock:
            self._ensure_open()
            if owner is not self._owner:
                raise WriterBusy("simulation writer is busy")
            transient = None
            if owner is None:
                deadline = time.monotonic() + 30
                while transient is None:
                    try:
                        transient = self._claim_writer()
                    except WriterBusy:
                        active = self._connection.execute(
                            "SELECT 1 FROM runs WHERE status='running' UNION ALL "
                            "SELECT 1 FROM experiment_batches WHERE status='running' LIMIT 1"
                        ).fetchone()
                        if active or time.monotonic() >= deadline:
                            raise
                        time.sleep(0.005)
            try:
                self._connection.execute("BEGIN IMMEDIATE")
                yield self._connection
                self._connection.commit()
            except BaseException:
                self._engine_cache.clear()
                self._connection.rollback()
                raise
            finally:
                if transient is not None:
                    self._release_writer(transient)

    def _require_manual_run(self, run_id: str) -> None:
        if self._connection.execute(
            "SELECT 1 FROM experiment_pairs WHERE baseline_id=? OR intervention_id=?", (run_id, run_id)
        ).fetchone():
            raise RuntimeError("experiment-managed runs are read-only")

    @staticmethod
    def _engine_class():
        try:
            from .engine import Engine
        except ImportError as exc:  # pragma: no cover - useful during partial installs
            raise RuntimeError("atlas.engine.Engine is unavailable") from exc
        return Engine

    @staticmethod
    def _extract_config(snapshot: dict[str, Any], engine: Any) -> tuple[Any, str | None]:
        if "config" in snapshot:
            return snapshot["config"], "config"
        if "effective_config" in snapshot:
            return snapshot["effective_config"], "effective_config"
        for name in ("effective_config", "config"):
            value = getattr(engine, name, None)
            if value is not None:
                return copy.deepcopy(value), name
        return None, None

    @staticmethod
    def _manifest(
        seed: int,
        scenario_id: str,
        treatment: str,
        max_ticks: int,
        snapshot: dict[str, Any],
        engine: Any,
        config: Any,
        config_key: str | None,
    ) -> dict[str, Any]:
        engine_class = type(engine)
        config_hash = None
        if config is not None:
            config_hash = hashlib.sha256(_json(config).encode("utf-8")).hexdigest()
        initial_metrics = engine.metrics()
        initial_world = engine.world_view()
        return {
            "manifest_version": 1,
            "seed": seed,
            "scenario_id": scenario_id,
            "scenario_version": snapshot.get("scenario_version", scenario_id),
            "treatment": treatment,
            "max_ticks": max_ticks,
            "engine_version": getattr(engine_class, "VERSION", getattr(engine_class, "__version__", "unknown")),
            "rules_version": snapshot.get("rules_version", snapshot.get("policy_version")),
            "policy_version": snapshot.get("policy_version"),
            "config_key": config_key,
            "config_hash": config_hash,
            "effective_config": config,
            "population": int(initial_metrics.get("population", len(engine.agent_views()))),
            "business_count": int(initial_metrics.get("businesses", len(initial_world.get("businesses", [])))),
            "llm_enabled": False,
        }

    def _row(self, run_id: str) -> sqlite3.Row:
        with self._lock:
            row = self._connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(run_id)
        return row

    @staticmethod
    def _run_dict(row: sqlite3.Row) -> dict[str, Any]:
        result = {
            "id": row["id"],
            "seed": row["seed"],
            "scenario_id": row["scenario_id"],
            "treatment": row["treatment"],
            "max_ticks": row["max_ticks"],
            "tick": row["tick"],
            "status": row["status"],
            "manifest": _parse(row["manifest_json"]),
        }
        if row["error"]:
            result["error"] = row["error"]
        return result

    def _snapshot(self, row: sqlite3.Row, tick: int | None = None) -> dict[str, Any]:
        target_tick = row["tick"] if tick is None else tick
        with self._lock:
            item = self._connection.execute(
                "SELECT payload FROM snapshots WHERE run_id = ? AND tick = ?",
                (row["id"], target_tick),
            ).fetchone()
        if item is None:
            raise KeyError(f"{row['id']}@{target_tick}")
        snapshot = _unblob(item["payload"])
        config_key = row["config_key"]
        if config_key and row["config_json"] is not None:
            snapshot[config_key] = _parse(row["config_json"])
        return snapshot

    @staticmethod
    def _stored_snapshot(snapshot: dict[str, Any], config_key: str | None) -> dict[str, Any]:
        result = snapshot.copy()
        if config_key:
            result.pop(config_key, None)
        return result

    def create(
        self,
        seed: int = 2026,
        scenario_id: str = "harbor_town_v001",
        treatment: str = "baseline",
        max_ticks: int = 720,
        *,
        run_id: str | None = None,
        _owner: object | None = None,
    ) -> dict[str, Any]:
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise ValueError("seed must be an integer")  # noqa: TRY004
        if not isinstance(scenario_id, str) or not scenario_id:
            raise ValueError("scenario_id must be a non-empty string")
        if treatment not in _TREATMENTS:
            raise ValueError(f"unknown treatment: {treatment}")
        if isinstance(max_ticks, bool) or not isinstance(max_ticks, int) or max_ticks <= 0:
            raise ValueError("max_ticks must be a positive integer")
        identifier = run_id or str(uuid.uuid4())
        if not isinstance(identifier, str) or not identifier:
            raise ValueError("run_id must be a non-empty string")

        engine_class = self._engine_class()
        engine = engine_class.new(seed=seed, scenario_id=scenario_id, treatment=treatment)
        snapshot = engine.snapshot()
        if not isinstance(snapshot, dict):
            raise RuntimeError("Engine.snapshot() must return an object")  # noqa: TRY004
        config, config_key = self._extract_config(snapshot, engine)
        if config is not None and config_key not in snapshot:
            snapshot[config_key] = copy.deepcopy(config)
        manifest = self._manifest(seed, scenario_id, treatment, max_ticks, snapshot, engine, config, config_key)
        tick = int(getattr(engine, "tick", snapshot.get("tick", 0)))
        if tick != 0:
            raise RuntimeError("new engine must start at tick 0")
        metrics = copy.deepcopy(engine.metrics())
        if not isinstance(metrics, dict):
            raise RuntimeError("Engine.metrics() must return an object")  # noqa: TRY004
        metrics.setdefault("tick", tick)
        digest = str(engine.core_digest())
        now = time.time()
        with self._tx(_owner) as conn:
            if _owner is None:
                self._require_manual_run(identifier)
            try:
                conn.execute(
                    """
                    INSERT INTO runs
                    (id, seed, scenario_id, treatment, max_ticks, tick, status,
                     manifest_json, config_json, config_key, version, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, 'paused', ?, ?, ?, 0, ?, ?)
                    """,
                    (
                        identifier,
                        seed,
                        scenario_id,
                        treatment,
                        max_ticks,
                        tick,
                        _json(manifest),
                        _json(config) if config is not None else None,
                        config_key,
                        now,
                        now,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"run already exists: {identifier}") from exc
            conn.execute(
                "INSERT INTO snapshots(run_id, tick, payload, core_digest) VALUES (?, ?, ?, ?)",
                (identifier, tick, _blob(self._stored_snapshot(snapshot, config_key)), digest),
            )
            conn.execute(
                "INSERT INTO metrics(run_id, tick, data_json) VALUES (?, ?, ?)",
                (identifier, tick, _json(metrics)),
            )
            conn.execute(
                "INSERT INTO stream(run_id, tick, kind, data_json) VALUES (?, ?, ?, ?)",
                (identifier, tick, "run.created", _json({"digest": digest})),
            )
            version = int(conn.execute("SELECT version FROM runs WHERE id=?", (identifier,)).fetchone()[0])
            self._engine_cache[identifier] = (tick, version, engine)
            return self._run_dict(conn.execute("SELECT * FROM runs WHERE id = ?", (identifier,)).fetchone())

    def runs(self) -> list[dict[str, Any]]:
        self._ensure_open()
        with self._lock:
            rows = self._connection.execute("SELECT * FROM runs ORDER BY created_at DESC, id DESC").fetchall()
        return [self._run_dict(row) for row in rows]

    def get(self, run_id: str) -> dict[str, Any]:
        self._ensure_open()
        return self._run_dict(self._row(run_id))

    @staticmethod
    def _normal_events(events: Any, tick: int) -> list[dict[str, Any]]:
        if events is None:
            return []
        if not isinstance(events, list):
            events = list(events)
        result = []
        for index, raw in enumerate(events):
            if not isinstance(raw, dict):
                raise RuntimeError("Engine.step() events must be objects")  # noqa: TRY004
            event = copy.deepcopy(raw)
            event.setdefault("id", f"{tick}:{index}")
            event.setdefault("tick", tick)
            event.setdefault("kind", "event")
            event.setdefault("actor", None)
            event.setdefault("location", None)
            event.setdefault("summary", "")
            event.setdefault("data", {})
            result.append(event)
        return result

    def _insert_events(self, conn: sqlite3.Connection, run_id: str, events: list[dict[str, Any]], tick: int) -> tuple[int, int]:
        previous = conn.execute("SELECT COALESCE(MAX(cursor), 0) FROM events WHERE run_id = ?", (run_id,)).fetchone()[0]
        cursor = int(previous)
        inserted = 0
        for event in events:
            event_id = str(event["id"])
            if conn.execute(
                "SELECT 1 FROM events WHERE run_id = ? AND event_id = ?", (run_id, event_id)
            ).fetchone():
                continue
            cursor += 1
            conn.execute(
                """
                INSERT INTO events
                (run_id, cursor, event_id, tick, kind, actor, location, summary, data_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    cursor,
                    event_id,
                    int(event.get("tick", tick)),
                    str(event.get("kind", "event")),
                    event.get("actor"),
                    event.get("location"),
                    str(event.get("summary", "")),
                    _json(event.get("data", {})),
                ),
            )
            inserted += 1
        return int(previous), cursor if inserted else int(previous)

    def advance(self, run_id: str, ticks: int = 1, *, _owner: object | None = None) -> dict[str, Any]:
        if isinstance(ticks, bool) or not isinstance(ticks, int) or ticks <= 0:
            raise ValueError("ticks must be a positive integer")
        self._ensure_open()
        engine_class = self._engine_class()
        for _ in range(ticks):
            with self._tx(_owner) as conn:
                if _owner is None:
                    self._require_manual_run(run_id)
                row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
                if row is None:
                    raise KeyError(run_id)
                if row["status"] in {"stopped", "completed", "failed"}:
                    raise RuntimeError(f"run is {row['status']}")
                if row["tick"] >= row["max_ticks"]:
                    if row["status"] != "completed":
                        conn.execute(
                            "UPDATE runs SET status = 'completed', version = version + 1, updated_at = ? WHERE id = ?",
                            (time.time(), run_id),
                        )
                    continue
                cached = self._engine_cache.get(run_id)
                if cached is not None and cached[0] == row["tick"] and cached[1] == row["version"]:
                    engine = cached[2]
                else:
                    engine = engine_class.restore(self._snapshot(row))
                started = time.perf_counter()
                try:
                    events = self._normal_events(engine.step(), int(row["tick"]) + 1)
                except BaseException:
                    self._engine_cache.pop(run_id, None)
                    raise
                new_tick = int(getattr(engine, "tick", -1))
                if new_tick != int(row["tick"]) + 1:
                    raise RuntimeError("Engine.step() must advance exactly one hour")
                if hasattr(engine, "snapshot_bytes"):
                    payload = zlib.compress(engine.snapshot_bytes(exclude=row["config_key"]), level=3)
                else:
                    payload = _blob(self._stored_snapshot(engine.snapshot(), row["config_key"]))
                digest = str(engine.core_digest())
                next_metrics = copy.deepcopy(engine.metrics())
                if not isinstance(next_metrics, dict):
                    raise RuntimeError("Engine.metrics() must return an object")  # noqa: TRY004
                next_metrics.setdefault("tick", new_tick)
                previous_cursor, event_cursor = self._insert_events(conn, run_id, events, new_tick)
                conn.execute(
                    "INSERT INTO snapshots(run_id, tick, payload, core_digest) VALUES (?, ?, ?, ?)",
                    (run_id, new_tick, payload, digest),
                )
                conn.execute(
                    "INSERT INTO metrics(run_id, tick, data_json) VALUES (?, ?, ?)",
                    (run_id, new_tick, _json(next_metrics)),
                )
                conn.execute(
                    "INSERT INTO timings(run_id, tick, duration_ms) VALUES (?, ?, ?)",
                    (run_id, new_tick, (time.perf_counter() - started) * 1000.0),
                )
                conn.execute(
                    "INSERT INTO stream(run_id, tick, kind, data_json) VALUES (?, ?, ?, ?)",
                    (
                        run_id,
                        new_tick,
                        "tick",
                        _json(
                            {
                                "event_after": previous_cursor,
                                "event_through": event_cursor,
                                "event_count": event_cursor - previous_cursor,
                                "digest": digest,
                            }
                        ),
                    ),
                )
                status = row["status"]
                if new_tick >= row["max_ticks"]:
                    status = "completed"
                conn.execute(
                    """
                    UPDATE runs
                    SET tick = ?, status = ?, version = version + 1, updated_at = ?
                    WHERE id = ?
                    """,
                    (new_tick, status, time.time(), run_id),
                )
                if status == "completed":
                    self._engine_cache.pop(run_id, None)
                    break
                self._engine_cache[run_id] = (new_tick, int(row["version"]) + 1, engine)
        return self.get(run_id)

    def state(self, run_id: str, tick: int | None = None) -> dict[str, Any]:
        self._ensure_open()
        row = self._row(run_id)
        if tick is not None and (isinstance(tick, bool) or not isinstance(tick, int) or tick < 0):
            raise ValueError("tick must be a non-negative integer")
        engine = self._engine_class().restore(self._snapshot(row, tick))
        return engine.world_view()

    def agents(self, run_id: str, tick: int | None = None) -> list[dict[str, Any]]:
        self._ensure_open()
        row = self._row(run_id)
        if tick is not None and (isinstance(tick, bool) or not isinstance(tick, int) or tick < 0):
            raise ValueError("tick must be a non-negative integer")
        result = self._engine_class().restore(self._snapshot(row, tick)).agent_views()
        return list(result)

    def metrics(self, run_id: str, after: int = -1, limit: int = 1000) -> list[dict[str, Any]]:
        self._ensure_open()
        _validate_limit(limit)
        if isinstance(after, bool) or not isinstance(after, int):
            raise ValueError("after must be an integer")  # noqa: TRY004
        self._row(run_id)
        with self._lock:
            rows = self._connection.execute(
                "SELECT data_json FROM metrics WHERE run_id = ? AND tick > ? ORDER BY tick LIMIT ?",
                (run_id, after, limit),
            ).fetchall()
        return [_parse(row["data_json"]) for row in rows]

    def events(self, run_id: str, after: int = 0, limit: int = 100, *, before: int | None = None,
               through_tick: int | None = None, order: str = "asc") -> list[dict[str, Any]]:
        self._ensure_open()
        _validate_limit(limit)
        if isinstance(after, bool) or not isinstance(after, int) or after < 0:
            raise ValueError("after must be a non-negative integer")
        if order not in {"asc", "desc"}:
            raise ValueError("order must be asc or desc")
        run = self._row(run_id)
        conditions = ["run_id=?", "cursor>?", "tick<=?"]
        params = [run_id, after, run["tick"] if through_tick is None else through_tick]
        if before is not None:
            conditions.append("cursor<?")
            params.append(before)
        with self._lock:
            rows = self._connection.execute(
                "SELECT cursor,event_id,tick,kind,actor,location,summary,data_json FROM events WHERE "
                + " AND ".join(conditions) + f" ORDER BY cursor {order} LIMIT ?", (*params, limit),
            ).fetchall()
        return [
            {
                "cursor": row["cursor"],
                "id": row["event_id"],
                "tick": row["tick"],
                "kind": row["kind"],
                "actor": row["actor"],
                "location": row["location"],
                "summary": row["summary"],
                "data": _parse(row["data_json"]),
            }
            for row in rows
        ]

    def stream(self, after: int = 0, limit: int = 100, run_id: str | None = None) -> list[dict[str, Any]]:
        self._ensure_open()
        _validate_limit(limit)
        if isinstance(after, bool) or not isinstance(after, int) or after < 0:
            raise ValueError("after must be a non-negative integer")
        if run_id is not None:
            self._row(run_id)
        if run_id is None:
            with self._lock:
                rows = self._connection.execute(
                    "SELECT cursor, run_id, tick, kind, data_json FROM stream WHERE cursor > ? ORDER BY cursor LIMIT ?",
                    (after, limit),
                ).fetchall()
        else:
            with self._lock:
                rows = self._connection.execute(
                    """
                    SELECT cursor, run_id, tick, kind, data_json
                    FROM stream WHERE run_id = ? AND cursor > ? ORDER BY cursor LIMIT ?
                    """,
                    (run_id, after, limit),
                ).fetchall()
        return [
            {
                "cursor": row["cursor"],
                "run_id": row["run_id"],
                "tick": row["tick"],
                "kind": row["kind"],
                "data": _parse(row["data_json"]),
            }
            for row in rows
        ]

    def digest(self, run_id: str, tick: int | None = None) -> str:
        self._ensure_open()
        row = self._row(run_id)
        target = row["tick"] if tick is None else tick
        if isinstance(target, bool) or not isinstance(target, int) or target < 0:
            raise ValueError("tick must be a non-negative integer")
        with self._lock:
            result = self._connection.execute(
                "SELECT core_digest FROM snapshots WHERE run_id = ? AND tick = ?", (run_id, target)
            ).fetchone()
        if result is None:
            raise KeyError(f"{run_id}@{target}")
        return str(result["core_digest"])

    def digests(self, run_id: str, through: int) -> list[str]:
        self._ensure_open()
        if isinstance(through, bool) or not isinstance(through, int):
            raise ValueError("through must be an integer")  # noqa: TRY004
        self._row(run_id)
        if through < 0:
            return []
        with self._lock:
            rows = self._connection.execute(
                "SELECT core_digest FROM snapshots WHERE run_id = ? AND tick <= ? ORDER BY tick",
                (run_id, through),
            ).fetchall()
        return [str(row["core_digest"]) for row in rows]

    def timings(self, run_id: str) -> dict[str, float]:
        self._ensure_open()
        self._row(run_id)
        with self._lock:
            values = [
                float(row["duration_ms"])
                for row in self._connection.execute(
                    "SELECT duration_ms FROM timings WHERE run_id = ? ORDER BY tick", (run_id,)
                ).fetchall()
            ]
        if not values:
            return {"mean_ms": 0.0, "p95_ms": 0.0}
        values.sort()
        index = max(0, math.ceil(len(values) * 0.95) - 1)
        return {"mean_ms": sum(values) / len(values), "p95_ms": values[index]}

    def _set_status(
        self, run_id: str, status: str, owner: object | None = None, *, managed: bool = False
    ) -> dict[str, Any]:
        with self._tx(owner) as conn:
            if not managed:
                self._require_manual_run(run_id)
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None:
                raise KeyError(run_id)
            if status == "running":
                if row["status"] in {"stopped", "completed", "failed"}:
                    raise RuntimeError(f"run is {row['status']}")
                conn.execute(
                    "UPDATE runs SET status='paused',version=version+1,updated_at=? WHERE status='running' "
                    "AND id<>? AND id NOT IN (SELECT baseline_id FROM experiment_pairs UNION ALL "
                    "SELECT intervention_id FROM experiment_pairs)", (time.time(), run_id),
                )
                if row["status"] != "running":
                    conn.execute(
                        "UPDATE runs SET status = 'running', version = version + 1, updated_at = ? WHERE id = ?",
                        (time.time(), run_id),
                    )
            elif status == "paused":
                if row["status"] == "running":
                    conn.execute(
                        "UPDATE runs SET status = 'paused', version = version + 1, updated_at = ? WHERE id = ?",
                        (time.time(), run_id),
                    )
            elif status == "stopped":
                if row["status"] not in {"completed", "failed", "stopped"}:
                    conn.execute(
                        "UPDATE runs SET status = 'stopped', version = version + 1, updated_at = ? WHERE id = ?",
                        (time.time(), run_id),
                    )
            else:
                raise ValueError(f"unknown status: {status}")
        return self.get(run_id)

    def resume(self, run_id: str) -> dict[str, Any]:
        if self._auto_run_id not in (None, run_id):
            raise WriterBusy("another run is busy")
        with self._lock:
            if self._auto_run_id == run_id and not self._auto_stop.is_set():
                return self.get(run_id)
            owner = self._claim_writer()
            try:
                result = self._set_status(run_id, "running", owner)
                self._auto_stop.clear()
                self._auto_run_id = run_id
                self._auto_thread = threading.Thread(
                    target=self._auto_worker, args=(run_id, owner), name=f"atlas-{run_id}", daemon=True
                )
                self._auto_thread.start()
            except BaseException:
                self._auto_run_id = None
                self._release_writer(owner)
                raise
        return result

    def _end_auto(self, run_id: str, status: str) -> dict[str, Any]:
        with self._lock:
            if self._auto_run_id != run_id:
                return self._set_status(run_id, status)
            self._auto_stop.set()
            result = self._set_status(run_id, status, self._owner)
            worker = self._auto_thread
        if worker is not None:
            worker.join()
        return result

    def pause(self, run_id: str) -> dict[str, Any]:
        return self._end_auto(run_id, "paused")

    def stop(self, run_id: str) -> dict[str, Any]:
        return self._end_auto(run_id, "stopped")

    def _mark_failed(self, run_id: str, error: BaseException, owner: object) -> None:
        try:
            with self._tx(owner) as conn:
                conn.execute(
                    """
                    UPDATE runs SET status = 'failed', error = ?, version = version + 1, updated_at = ?
                    WHERE id = ? AND status = 'running'
                    """,
                    (str(error), time.time(), run_id),
                )
        except (sqlite3.Error, RuntimeError):
            pass

    def _auto_worker(self, run_id: str, owner: object) -> None:
        try:
            while not self._auto_stop.is_set():
                with self._lock:
                    if self._auto_stop.is_set() or self.advance(run_id, _owner=owner)["status"] == "completed":
                        return
                time.sleep(0)
        except Exception as exc:
            logging.getLogger(__name__).exception("automatic simulation failed for %s", run_id)
            self._mark_failed(run_id, exc, owner)
        finally:
            with self._lock:
                try:
                    self._set_status(run_id, "paused", owner)
                finally:
                    self._auto_run_id = None
                    self._release_writer(owner)

