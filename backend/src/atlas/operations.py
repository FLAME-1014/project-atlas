"""Safe local SQLite operations for ATLAS operators."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import statistics
from contextlib import closing
from pathlib import Path
from typing import Any, Literal

from . import __version__

SCHEMA_VERSION = 1
REQUIRED_TABLES = {
    "runs", "snapshots", "metrics", "events", "timings", "stream", "experiment_batches", "experiment_pairs",
}
_META_SCHEMA = """
CREATE TABLE IF NOT EXISTS atlas_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
"""


class ReportNotReady(RuntimeError):
    """A research export cannot be published before its full batch completes."""


def run_migrations(connection: sqlite3.Connection) -> None:
    has_metadata = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='atlas_meta'"
    ).fetchone()
    current = int(dict(connection.execute("SELECT key,value FROM atlas_meta").fetchall()).get("schema_version", 0)) if has_metadata else 0
    if current > SCHEMA_VERSION:
        raise ValueError(f"database schema {current} is newer than supported schema {SCHEMA_VERSION}")
    if current == SCHEMA_VERSION:
        connection.execute(
            "INSERT INTO atlas_meta(key,value) VALUES('application_version',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (__version__,),
        )
        return
    if current == 0:
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )}
        if tables and not REQUIRED_TABLES <= tables:
            raise ValueError(f"database does not match ATLAS schema; missing {sorted(REQUIRED_TABLES - tables)}")
    connection.execute("BEGIN IMMEDIATE")
    try:
        connection.execute(_META_SCHEMA)
        connection.executemany(
            "INSERT INTO atlas_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (("schema_version", "1"), ("application_version", __version__)),
        )
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


def validate_existing_database(path: str | Path) -> None:
    resolved = Path(path).expanduser().resolve()
    if not resolved.is_file() or resolved.stat().st_size == 0:
        return
    with closing(_connect(resolved, read_only=True)) as connection:
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )}
        if "atlas_meta" in tables:
            metadata = dict(connection.execute("SELECT key,value FROM atlas_meta").fetchall())
            try:
                version = int(metadata.get("schema_version", 0))
            except ValueError as exc:
                raise ValueError("invalid ATLAS schema version") from exc
            if not 1 <= version <= SCHEMA_VERSION:
                raise ValueError(f"unsupported ATLAS schema version {version}; expected {SCHEMA_VERSION}")
            if not REQUIRED_TABLES <= tables:
                raise ValueError(f"ATLAS database is missing tables: {sorted(REQUIRED_TABLES - tables)}")
        elif not REQUIRED_TABLES <= tables:
            raise ValueError(f"database does not match ATLAS schema; missing {sorted(REQUIRED_TABLES - tables)}")


def _connect(path: str | Path, *, read_only: bool = False) -> sqlite3.Connection:
    resolved = Path(path).expanduser().resolve()
    if read_only:
        connection = sqlite3.connect(f"{resolved.as_uri()}?mode=ro", uri=True)
    else:
        connection = sqlite3.connect(resolved)
    connection.row_factory = sqlite3.Row
    return connection


def inspect_database(path: str | Path) -> dict[str, Any]:
    resolved = Path(path).expanduser().resolve()
    if not resolved.is_file():
        raise FileNotFoundError(resolved)
    with _connect(resolved, read_only=True) as connection:
        quick_check = str(connection.execute("PRAGMA quick_check").fetchone()[0])
        foreign_key_violations = [dict(row) for row in connection.execute("PRAGMA foreign_key_check")]
        metadata = {}
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )}
        if "atlas_meta" in tables:
            metadata = dict(connection.execute("SELECT key,value FROM atlas_meta").fetchall())
            version = int(metadata.get("schema_version", 0))
            if not 1 <= version <= SCHEMA_VERSION:
                raise ValueError(f"unsupported ATLAS schema version {version}; expected {SCHEMA_VERSION}")
        elif not REQUIRED_TABLES <= tables:
            raise ValueError(f"database does not match ATLAS schema; missing {sorted(REQUIRED_TABLES - tables)}")
        run_count = int(connection.execute("SELECT count(*) FROM runs").fetchone()[0])
        batch_count = int(connection.execute("SELECT count(*) FROM experiment_batches").fetchone()[0])
        page_count = int(connection.execute("PRAGMA page_count").fetchone()[0])
        page_size = int(connection.execute("PRAGMA page_size").fetchone()[0])
    wal = Path(f"{resolved}-wal")
    return {
        "database": str(resolved),
        "database_bytes": resolved.stat().st_size,
        "wal_bytes": wal.stat().st_size if wal.exists() else 0,
        "page_count": page_count,
        "page_size": page_size,
        "schema_version": int(metadata.get("schema_version", 0)),
        "application_version": metadata.get("application_version"),
        "quick_check": quick_check,
        "foreign_key_violations": foreign_key_violations,
        "run_count": run_count,
        "batch_count": batch_count,
    }


def checkpoint_database(path: str | Path) -> dict[str, Any]:
    resolved = Path(path).expanduser().resolve()
    before = inspect_database(resolved)
    with closing(_connect(resolved)) as connection:
        if connection.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
            raise ValueError("SQLite database is not in WAL mode")
        result = connection.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
    after = inspect_database(resolved)
    return {
        "database": str(resolved),
        "wal_bytes_before": before["wal_bytes"],
        "wal_bytes_after": after["wal_bytes"],
        "busy": int(result[0]),
        "frames_checkpointed": int(result[2]),
    }


def backup_database(source: str | Path, destination: str | Path) -> dict[str, Any]:
    source_path = Path(source).expanduser().resolve()
    destination_path = Path(destination).expanduser().resolve()
    if source_path == destination_path:
        raise ValueError("backup destination must be different from source")
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    inspect_database(source_path)
    if destination_path.exists():
        raise FileExistsError(destination_path)
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = destination_path.with_name(f".{destination_path.name}.{os.urandom(8).hex()}.tmp")
    try:
        with closing(_connect(source_path, read_only=True)) as source_connection, closing(
            sqlite3.connect(temporary_path)
        ) as destination_connection:
            source_connection.backup(destination_connection)
        os.link(temporary_path, destination_path)
    finally:
        temporary_path.unlink(missing_ok=True)
    with destination_path.open("rb") as backup_file:
        digest = hashlib.file_digest(backup_file, "sha256").hexdigest()
    return {
        "source": str(source_path),
        "destination": str(destination_path),
        "bytes": destination_path.stat().st_size,
        "sha256": digest,
    }


def export_experiment_report(runtime, coordinator, batch_id: str, format: Literal["json", "csv"]) -> str | bytes:
    import csv
    import io
    import json

    batch = coordinator.get(batch_id)
    if batch["status"] != "completed" or batch["completed_runs"] != batch["total_runs"]:
        raise ReportNotReady("experiment results are available only after the complete batch finishes")
    pair_rows = []
    audits = []
    with closing(_connect(runtime.db_path, read_only=True)) as connection:
        for pair in batch["pairs"]:
            for role, run_id in (("baseline", pair["baseline_id"]), ("intervention", pair["intervention_id"])):
                run = connection.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
                if run is None or run["status"] != "completed" or run["tick"] != run["max_ticks"]:
                    raise ReportNotReady("experiment results are missing a completed run")
                metric_row = connection.execute(
                    "SELECT data_json FROM metrics WHERE run_id=? AND tick=?", (run_id, run["max_ticks"])
                ).fetchone()
                if metric_row is None:
                    raise ReportNotReady("experiment results are missing the final metric")
                audits.append({
                    "run_id": run_id,
                    "seed": pair["seed"],
                    "role": role,
                    "treatment": pair["treatment"],
                    "tick": run["tick"],
                    "metric": json.loads(metric_row["data_json"]),
                })
            if pair["pre_equal"] is not True or "delta" not in pair:
                raise ReportNotReady("experiment pair is missing complete matching evidence")
            for key, value in pair["delta"].items():
                pair_rows.append({
                    "treatment": pair["treatment"],
                    "seed": pair["seed"],
                    "metric": key,
                    "baseline": pair["baseline"][key],
                    "intervention": pair["intervention"][key],
                    "delta": value,
                    "pre_equal": pair["pre_equal"],
                })
    if format == "csv":
        buffer = io.StringIO(newline="")
        fields = ("treatment", "seed", "metric", "baseline", "intervention", "delta", "pre_equal")
        writer = csv.DictWriter(buffer, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(pair_rows)
        return buffer.getvalue()
    if format != "json":
        raise ValueError("format must be json or csv")
    summaries = {}
    for treatment in batch["treatments"]:
        summaries[treatment] = {}
        for metric in batch["summary"][treatment]:
            values = [row["delta"] for row in pair_rows if row["treatment"] == treatment and row["metric"] == metric]
            summaries[treatment][metric] = {
                "pairs": len(values),
                "mean": statistics.mean(values) if values else None,
                "sample_sd": statistics.stdev(values) if len(values) > 1 else None,
            }
    report = {
        "application_version": __version__,
        "audit": {"pair_count": len(batch["pairs"]), "run_count": len(audits),
                  "all_pre_equal": all(pair["pre_equal"] is True for pair in batch["pairs"]),
                  "all_runs_completed": len(audits) == batch["total_runs"]},
        "batch": batch,
        "pairs": pair_rows,
        "runs": audits,
        "summary": summaries,
    }
    return json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
