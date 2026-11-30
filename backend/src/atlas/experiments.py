"""Durable, seed-matched research jobs for Harbor Town."""

from __future__ import annotations

import json
import logging
import sqlite3
import statistics
import threading
import time
import uuid
from typing import Any

from .runtime import Runtime, WriterBusy

_TREATMENTS = {"food_shortage", "road_closure", "new_shop"}
_OUTCOMES = (
    "employment_rate",
    "mean_hunger",
    "mean_fatigue",
    "mean_social",
    "mean_economic",
    "mean_price",
    "shop_stock",
    "sales_units",
    "commute_hours",
    "new_shop_sales",
    "total_cash",
)
_DISCLAIMER = (
    "探索性结果，不代表统计显著性或现实社会预测。配对样本使用相同种子；配对差值为干预组减基线组，"
    "SD 为不同种子的配对差值样本标准差。"
)

class ExperimentCoordinator:
    """Execute durable seed-matched experiments on the shared runtime."""

    def __init__(self, runtime: Runtime, *, start_worker: bool = True):
        self.runtime = runtime
        self._condition = threading.Condition()
        self._closing = False
        self._worker = None
        if start_worker:
            self._worker = threading.Thread(target=self._work, name="atlas-experiments", daemon=True)
            self._worker.start()

    def create(
        self,
        replicates: int = 10,
        seed: int = 2026,
        treatments: list[str] | None = None,
        *,
        max_ticks: int = 720,
    ) -> dict[str, Any]:
        if isinstance(replicates, bool) or not isinstance(replicates, int) or not 1 <= replicates <= 20:
            raise ValueError("replicates must be between 1 and 20")
        if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
            raise ValueError("seed must be a non-negative integer")
        if isinstance(max_ticks, bool) or not isinstance(max_ticks, int) or not 169 <= max_ticks <= 720:
            raise ValueError("max_ticks must be between 169 and 720 for a day-eight intervention")
        selected = list(treatments) if treatments is not None else sorted(_TREATMENTS)
        if not selected or len(selected) != len(set(selected)) or any(value not in _TREATMENTS for value in selected):
            raise ValueError("treatments must be unique supported interventions")
        identifier = str(uuid.uuid4())
        jobs = len(selected) * replicates * 2
        now = time.time()
        with self.runtime._tx() as connection:
            connection.execute(
                "INSERT INTO experiment_batches "
                "(id,status,replicates,seed,treatments_json,max_ticks,total_runs,next_index,created_at,updated_at) "
                "VALUES (?,'queued',?,?,?,?,?,0,?,?)",
                (identifier, replicates, seed, json.dumps(selected), max_ticks, jobs, now, now),
            )
            index = 0
            for treatment in selected:
                for replicate in range(replicates):
                    paired_seed = seed + replicate
                    baseline_id = str(uuid.uuid5(uuid.UUID(identifier), f"{index}:{treatment}:{paired_seed}:baseline"))
                    intervention_id = str(uuid.uuid5(uuid.UUID(identifier), f"{index}:{treatment}:{paired_seed}:{treatment}"))
                    connection.execute(
                        "INSERT INTO experiment_pairs(batch_id,treatment,seed,baseline_id,intervention_id) VALUES(?,?,?,?,?)",
                        (identifier, treatment, paired_seed, baseline_id, intervention_id),
                    )
                    index += 1
        with self._condition:
            self._condition.notify_all()
        return self.get(identifier)

    def list(self) -> list[dict[str, Any]]:
        with self.runtime._lock:
            self.runtime._ensure_open()
            rows = self.runtime._connection.execute(
                "SELECT id FROM experiment_batches ORDER BY created_at DESC, id DESC"
            ).fetchall()
        return [self.get(row["id"]) for row in rows]

    def owns_run(self, run_id: str) -> bool:
        with self.runtime._lock:
            self.runtime._ensure_open()
            return self.runtime._connection.execute(
                "SELECT 1 FROM experiment_pairs WHERE baseline_id=? OR intervention_id=? LIMIT 1",
                (run_id, run_id),
            ).fetchone() is not None

    def get(self, batch_id: str) -> dict[str, Any]:
        with self.runtime._lock:
            self.runtime._ensure_open()
            connection = self.runtime._connection
            row = connection.execute("SELECT * FROM experiment_batches WHERE id=?", (batch_id,)).fetchone()
            if row is None:
                raise KeyError(batch_id)
            pair_rows = connection.execute(
                "SELECT treatment,seed,baseline_id,intervention_id FROM experiment_pairs "
                "WHERE batch_id=? ORDER BY treatment,seed",
                (batch_id,),
            ).fetchall()
            live_progress = connection.execute(
                "SELECT r.id,r.tick,r.max_ticks,r.status,m.data_json FROM runs r "
                "LEFT JOIN metrics m ON m.run_id=r.id AND m.tick=r.max_ticks WHERE r.id IN "
                "(SELECT baseline_id FROM experiment_pairs WHERE batch_id=? UNION ALL "
                "SELECT intervention_id FROM experiment_pairs WHERE batch_id=?)",
                (batch_id, batch_id),
            ).fetchall()
            ready = {run["id"]: run for run in live_progress}
            complete = row["status"] == "completed" and len(ready) == row["total_runs"] and all(
                run["status"] == "completed" and run["tick"] == run["max_ticks"] == row["max_ticks"]
                and run["data_json"] for run in live_progress
            )
            pre_equal = {}
            for pair in pair_rows:
                ids = (pair["baseline_id"], pair["intervention_id"])
                if all(identifier in ready and ready[identifier]["tick"] >= 168 for identifier in ids):
                    matches = connection.execute(
                        "SELECT count(*) FROM snapshots a JOIN snapshots b ON b.tick=a.tick "
                        "AND b.core_digest=a.core_digest WHERE a.run_id=? AND b.run_id=? AND a.tick BETWEEN 0 AND 168",
                        ids,
                    ).fetchone()[0]
                    pre_equal[ids] = matches == 169
        current_run = next((run for run in live_progress if run["id"] == row["current_run_id"]), None)
        visible_progress = sum(
            min(int(run["tick"]) / max(1, int(run["max_ticks"])), 1.0) for run in live_progress
        )
        progress = (
            round(visible_progress * 100 / int(row["total_runs"]), 1)
            if row["total_runs"] else 100.0
        )
        pairs = []
        deltas: dict[str, dict[str, list[float]]] = {name: {key: [] for key in _OUTCOMES} for name in _TREATMENTS}
        for pair in pair_rows:
            left = ready.get(pair["baseline_id"])
            right = ready.get(pair["intervention_id"])
            item: dict[str, Any] = {
                "treatment": pair["treatment"],
                "seed": pair["seed"],
                "baseline_id": pair["baseline_id"],
                "intervention_id": pair["intervention_id"],
                "pre_equal": pre_equal.get((pair["baseline_id"], pair["intervention_id"])),
            }
            item["baseline_status"] = left["status"] if left else None
            item["intervention_status"] = right["status"] if right else None
            if complete:
                left_metric, right_metric = json.loads(left["data_json"]), json.loads(right["data_json"])
                baseline = {key: left_metric[key] for key in _OUTCOMES}
                intervention = {key: right_metric[key] for key in _OUTCOMES}
                delta = {key: round(intervention[key] - baseline[key], 4) for key in _OUTCOMES}
                item.update(baseline=baseline, intervention=intervention, delta=delta)
                for key, value in delta.items():
                    deltas[pair["treatment"]][key].append(value)
            pairs.append(item)
        summary = {
            treatment: {
                key: {
                    "mean": round(statistics.mean(values), 4),
                    "sd": round(statistics.stdev(values), 4) if len(values) > 1 else None,
                }
                for key, values in metrics.items()
            }
            for treatment, metrics in deltas.items()
            if complete and treatment in json.loads(row["treatments_json"])
        }
        result = {
            "id": row["id"],
            "status": row["status"],
            "replicates": row["replicates"],
            "seed": row["seed"],
            "max_ticks": row["max_ticks"],
            "duration_days": round(int(row["max_ticks"]) / 24, 1),
            "treatments": json.loads(row["treatments_json"]),
            "completed_runs": row["completed_runs"],
            "total_runs": row["total_runs"],
            "progress_percent": progress,
            "current_run": (
                {"id": current_run["id"], "tick": current_run["tick"], "max_ticks": current_run["max_ticks"]}
                if current_run else None
            ),
            "pairs": pairs,
            "summary": summary,
            "error": row["error"],
            "disclaimer": _DISCLAIMER,
        }
        return result

    def _work(self) -> None:
        candidate = ("SELECT * FROM experiment_batches WHERE status IN ('queued','running') "
                     "ORDER BY (status='running') DESC,created_at,id LIMIT 1")
        while True:
            with self._condition:
                if self._closing:
                    return
            with self.runtime._lock:
                if self.runtime._closed:
                    return
                pending = self.runtime._connection.execute(candidate).fetchone()
            try:
                owner = self.runtime._claim_writer() if pending else None
            except WriterBusy:
                owner = None
            if owner is None:
                with self._condition:
                    if not self._closing:
                        self._condition.wait(timeout=0.25)
                continue
            try:
                with self.runtime._tx(owner) as connection:
                    row = connection.execute(candidate).fetchone()
                    if row is None:
                        continue
                    connection.execute("UPDATE experiment_batches SET status='running',error=NULL,updated_at=? WHERE id=?",
                                       (time.time(), row["id"]))
                try:
                    self._execute(row, owner)
                except Exception as exc:
                    logging.getLogger(__name__).exception("experiment %s failed", row["id"])
                    with self.runtime._tx(owner) as connection:
                        connection.execute(
                            "UPDATE runs SET status='failed',error=?,version=version+1 WHERE status='running' AND "
                            "id=(SELECT current_run_id FROM experiment_batches WHERE id=?)", (str(exc)[:1200], row["id"]),
                        )
                        connection.execute(
                            "UPDATE experiment_batches SET status='failed',error=?,updated_at=? WHERE id=?",
                            (str(exc)[:1200], time.time(), row["id"]),
                        )
                finally:
                    with self.runtime._tx(owner) as connection:
                        connection.execute(
                            "UPDATE runs SET status='paused',version=version+1,updated_at=? WHERE status='running' "
                            "AND id=(SELECT current_run_id FROM experiment_batches WHERE id=?)", (time.time(), row["id"]),
                        )
                        connection.execute(
                            "UPDATE experiment_batches SET status='queued',current_run_id=NULL,updated_at=? "
                            "WHERE id=? AND status='running'", (time.time(), row["id"]),
                        )
            finally:
                self.runtime._release_writer(owner)

    def _execute(self, row: sqlite3.Row, owner: object) -> None:
        batch_id = row["id"]
        with self.runtime._lock:
            pairs = self.runtime._connection.execute(
                "SELECT * FROM experiment_pairs WHERE batch_id=? ORDER BY treatment,seed", (batch_id,),
            ).fetchall()
        jobs = [(pair["seed"], treatment, identifier) for pair in pairs for treatment, identifier in
                (("baseline", pair["baseline_id"]), (pair["treatment"], pair["intervention_id"]))]
        for index in range(row["next_index"], len(jobs)):
            if self._closing:
                return
            seed, treatment, run_id = jobs[index]
            with self.runtime._tx(owner) as connection:
                connection.execute("UPDATE experiment_batches SET current_run_id=?,updated_at=? WHERE id=?",
                                   (run_id, time.time(), batch_id))
            try:
                current = self.runtime.get(run_id)
            except KeyError:
                current = self.runtime.create(seed, treatment=treatment, max_ticks=row["max_ticks"], run_id=run_id,
                                              _owner=owner)
            if current["status"] != "completed":
                current = self.runtime._set_status(run_id, "running", owner, managed=True)
            while current["tick"] < current["max_ticks"]:
                if self._closing:
                    return
                current = self.runtime.advance(run_id, _owner=owner)
            with self.runtime._tx(owner) as connection:
                if current["status"] != "completed" or not connection.execute(
                    "SELECT 1 FROM metrics WHERE run_id=? AND tick=?", (run_id, row["max_ticks"])
                ).fetchone():
                    raise RuntimeError(f"run {run_id} has no fully committed outcome")
                connection.execute(
                    "UPDATE experiment_batches SET completed_runs=?,next_index=?,current_run_id=NULL,updated_at=? WHERE id=?",
                    (index + 1, index + 1, time.time(), batch_id),
                )
        with self.runtime._tx(owner) as connection:
            connection.execute(
                "UPDATE experiment_batches SET status='completed',updated_at=? WHERE id=? AND next_index=total_runs",
                (time.time(), batch_id),
            )

    def close(self, *, wait: bool = True) -> None:
        with self._condition:
            self._closing = True
            self._condition.notify_all()
        if wait and self._worker is not None and self._worker is not threading.current_thread():
            self._worker.join()
