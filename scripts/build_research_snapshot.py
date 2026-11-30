"""Build a checked UI snapshot from the accepted Harbor Town study artifacts."""

from __future__ import annotations

import csv
import hashlib
import json
import statistics
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
ACCEPTANCE = ROOT / "experiments" / "acceptance-final-20261124-182041-892123"
DEFAULT_OUTPUT = ROOT / "frontend" / "src" / "data" / "validated-study.json"
PUBLIC_OUTPUT = ROOT / "frontend" / "public" / "research" / "accepted-study.json"

TREATMENTS = ("food_shortage", "road_closure", "new_shop")
OUTCOMES = (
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


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_snapshot() -> dict[str, Any]:
    report_path = ACCEPTANCE / "report.json"
    summary_path = ACCEPTANCE / "summary.csv"
    pairs_path = ACCEPTANCE / "pairs.csv"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    audit = report["audit"]
    if (audit["runs"], audit["pairs"], audit["equal_pre_period_ticks_per_pair"]) != (60, 30, 169):
        raise ValueError("accepted report does not match the expected 60-run paired study")
    if audit["database_sha256"] != "7f7d3f7717677d097ea5473611de51f89958c915e1823b170839d9c314ef0d7d":
        raise ValueError("accepted database fingerprint differs from the published verification record")

    pairs: dict[tuple[str, str], dict[str, Any]] = {}
    with pairs_path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            key = (row["treatment"], row["metric"])
            pair_rows = pairs.setdefault(key, {})
            seed = int(row["seed"])
            if seed in pair_rows or row["pre_equal"] != "True":
                raise ValueError(f"invalid or duplicate paired evidence for {key} seed {seed}")
            pair_rows[seed] = {
                "seed": seed,
                "delta": float(row["delta"]),
                "baseline_run_id": row["baseline_id"],
                "intervention_run_id": row["intervention_id"],
            }

    results: dict[str, dict[str, dict[str, Any]]] = {treatment: {} for treatment in TREATMENTS}
    summary_count = 0
    with summary_path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            treatment, metric = row["treatment"], row["metric"]
            if treatment not in results or metric not in OUTCOMES:
                raise ValueError(f"unexpected result row: {treatment}/{metric}")
            evidence = pairs.get((treatment, metric), {})
            expected_seeds = list(range(2026, 2036))
            if sorted(evidence) != expected_seeds or int(row["pairs"]) != len(expected_seeds):
                raise ValueError(f"incomplete paired data for {treatment}/{metric}")
            deltas = [evidence[seed]["delta"] for seed in expected_seeds]
            mean_delta = statistics.mean(deltas)
            sample_sd = statistics.stdev(deltas)
            if round(mean_delta, 4) != round(float(row["mean_delta"]), 4):
                raise ValueError(f"mean does not reconcile for {treatment}/{metric}")
            if round(sample_sd, 4) != round(float(row["sample_sd"]), 4):
                raise ValueError(f"sample SD does not reconcile for {treatment}/{metric}")
            results[treatment][metric] = {
                "pairs": len(deltas),
                "mean_delta": round(mean_delta, 4),
                "sample_sd": round(sample_sd, 4),
                "seed_deltas": [{"seed": seed, "delta": evidence[seed]["delta"]} for seed in expected_seeds],
            }
            summary_count += 1

    if summary_count != len(TREATMENTS) * len(OUTCOMES) or len(pairs) != summary_count:
        raise ValueError("accepted summary and pair-level files are incomplete")
    for treatment in TREATMENTS:
        if set(results[treatment]) != set(OUTCOMES):
            raise ValueError(f"accepted outcomes are incomplete for {treatment}")

    return {
        "title": "Harbor Town · 离线配对验收",
        "batch_id": report["batch"]["id"],
        "scenario_id": "harbor_town_v001",
        "seeds": list(range(2026, 2036)),
        "horizon_ticks": report["batch"]["max_ticks"],
        "intervention_start_tick": 169,
        "intervention_end_tick_exclusive": 337,
        "results_tick": report["batch"]["max_ticks"],
        "treatments": {
            "food_shortage": {
                "label": "食物短缺",
                "description": "第 8–14 天每店每次补货上限从 12 件降至 4 件。",
            },
            "road_closure": {
                "label": "港区道路封闭",
                "description": "第 8–14 天封闭港区至市场的主干道。",
            },
            "new_shop": {
                "label": "新商店进入",
                "description": "第 8 天 Tideway Foods 在南市场开业，初始库存 40 件。",
            },
        },
        "outcomes": list(OUTCOMES),
        "results": results,
        "audit": {
            "completed_runs": audit["runs"],
            "paired_comparisons": audit["pairs"],
            "pre_period_equal_pairs": audit["pairs"],
            "pre_period_snapshots_per_pair": audit["equal_pre_period_ticks_per_pair"],
            "snapshots_audited": audit["snapshots_audited"],
            "events_audited": audit["events_audited"],
            "simulated_hours": audit["simulated_hours"],
            "database_sha256": audit["database_sha256"],
            "source_artifacts": {
                name: sha256(path)
                for name, path in (("report.json", report_path), ("summary.csv", summary_path), ("pairs.csv", pairs_path))
            },
        },
    }


def main() -> None:
    DEFAULT_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    PUBLIC_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(build_snapshot(), ensure_ascii=False, indent=2) + "\n"
    DEFAULT_OUTPUT.write_text(encoded, encoding="utf-8")
    PUBLIC_OUTPUT.write_text(encoded, encoding="utf-8")
    print(f"Wrote validated study snapshot: {DEFAULT_OUTPUT}")


if __name__ == "__main__":
    main()
