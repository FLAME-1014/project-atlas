"""Run one fresh offline acceptance batch and independently audit the committed database."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sqlite3
import statistics
import time
import zlib
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from atlas.experiments import ExperimentCoordinator
from atlas.runtime import Runtime

ROOT = Path(__file__).resolve().parents[1]
TREATMENTS = ("food_shortage", "road_closure", "new_shop")
CORE_FIELDS = ("tick", "residents", "businesses", "jobs", "roads_open", "counters", "accounting")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def accounts(state):
    ledger = state["accounting"]
    cash = {key: resident["cash"] for key, resident in state["residents"].items()}
    cash.update({key: shop["cash"] for key, shop in state["businesses"].items()})
    cash.update(supplier=ledger["supplier_cash"], reserve=ledger["entrant_reserve_cash"])
    stock = {key: shop["stock"] for key, shop in state["businesses"].items()}
    stock.update(supplier=ledger["supplier_stock"], reserve=ledger["entrant_reserve_stock"], eaten=state["counters"]["eaten_units"])
    return cash, stock


def audit_run(connection, run):
    identifier, horizon = run["id"], run["max_ticks"]
    require(run["status"] == "completed" and run["tick"] == horizon, f"{identifier}: incomplete run")
    config = json.loads(run["config_json"])
    manifest = json.loads(run["manifest_json"])
    require(not manifest["llm_enabled"] and config == manifest["effective_config"], f"{identifier}: inconsistent configuration")
    hash_config = hashlib.sha256(json.dumps(config, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()).hexdigest()
    require(hash_config == manifest["config_hash"], f"{identifier}: config digest")
    events = defaultdict(list)
    for number, event in enumerate(connection.execute("SELECT * FROM events WHERE run_id=? ORDER BY cursor", (identifier,)), 1):
        require(event["cursor"] == number and 1 <= event["tick"] <= horizon, f"{identifier}: domain cursor")
        events[event["tick"]].append(event)
    notices = list(connection.execute("SELECT tick,kind,data_json FROM stream WHERE run_id=? ORDER BY cursor", (identifier,)))
    require([item["tick"] for item in notices] == list(range(horizon + 1)), f"{identifier}: stream coverage")
    for table, count in (("snapshots", horizon + 1), ("metrics", horizon + 1), ("timings", horizon)):
        actual = connection.execute(f"SELECT count(*) FROM {table} WHERE run_id=?", (identifier,)).fetchone()[0]
        require(actual == count, f"{identifier}: {table} coverage {actual}/{count}")
    rows = connection.execute(
        "SELECT s.tick,s.payload,s.core_digest,m.data_json FROM snapshots s JOIN metrics m USING(run_id,tick) "
        "WHERE s.run_id=? ORDER BY s.tick", (identifier,),
    )
    delivered = Counter()
    event_count = supplier_payments = wage_payments = retail_payments = 0
    snapshots = 0
    for tick, row in enumerate(rows):
        where = f"{identifier}@{tick}"
        snapshot = json.loads(zlib.decompress(row["payload"]))
        metric = json.loads(row["data_json"])
        state = snapshot["state"]
        require(row["tick"] == snapshot["tick"] == state["tick"] == metric["tick"] == tick, f"{where}: tick gap")
        require(snapshot["seed"] == run["seed"] and snapshot["treatment"] == run["treatment"], f"{where}: snapshot identity")
        digest = hashlib.sha256(json.dumps({key: state[key] for key in CORE_FIELDS}, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        notice = json.loads(notices[tick]["data_json"])
        require(digest == row["core_digest"] == notice["digest"], f"{where}: core digest mismatch")
        actual_cash, actual_stock = accounts(state)
        if tick == 0:
            initial_cash, initial_stock = sum(actual_cash.values()), sum(actual_stock.values())
            cash, stock = actual_cash.copy(), actual_stock.copy()
        for event in events[tick]:
            data, actor, kind = json.loads(event["data_json"]), event["actor"], event["kind"]
            if kind == "inventory_changed":
                units, payment = data["delta"], data["payment"]
                require(units > 0 and payment == units * config["economy"]["wholesale_price"], f"{where}: supplier payment")
                stock[actor] += units
                stock["supplier"] -= units
                cash[actor] -= payment
                cash["supplier"] += payment
                delivered[tick // 24] += units
                supplier_payments += payment
                require(cash["supplier"] == data["supplier_cash"], f"{where}: supplier cash")
            elif kind == "item_purchased":
                units, payment = data["units"], data["price"] * data["units"]
                shop = data["business_id"]
                cash[actor] -= payment
                cash[shop] += payment
                stock[shop] -= units
                stock["eaten"] += units
                retail_payments += payment
            elif kind == "wage_paid":
                cash[actor] += data["amount"]
                cash[data["business_id"]] -= data["amount"]
                wage_payments += data["amount"]
            elif kind == "business_opened":
                require(tick == 169 and actor not in cash and data["source"] == "entrant_reserve", f"{where}: entrant")
                cash[actor], stock[actor] = 2000, 40
                cash["reserve"] -= 2000
                stock["reserve"] -= 40
        require(cash == actual_cash and stock == actual_stock, f"{where}: event ledger disagrees with accounts")
        balances = (*cash.values(), *stock.values())
        require(all(type(value) is int and value >= 0 for value in balances), f"{where}: invalid balance")
        require(sum(cash.values()) == initial_cash == metric["total_cash"] == state["accounting"]["initial_cash"], f"{where}: cash conservation")
        require(sum(stock.values()) == initial_stock == state["accounting"]["initial_stock"], f"{where}: stock conservation")
        require(all(shop["stock"] == 0 for shop in state["businesses"].values() if shop["kind"] == "repair"), f"{where}: repair inventory")
        require(metric["shop_stock"] == sum(shop["stock"] for shop in state["businesses"].values()) and
                metric["supplier_stock"] == stock["supplier"] and metric["sales_units"] == metric["eaten_units"] == stock["eaten"], f"{where}: stock metrics")
        if tick:
            require(notices[tick]["kind"] == "tick" and notice["event_after"] == event_count and
                    notice["event_count"] == len(events[tick]), f"{where}: event range")
        event_count += len(events[tick])
        if tick:
            require(notice["event_through"] == event_count, f"{where}: event cursor")
        snapshots += 1
    require(snapshots == horizon + 1, f"{identifier}: missing snapshot or metric")
    require(max(delivered.values(), default=0) <= config["economy"]["supplier_daily_capacity"], f"{identifier}: supplier capacity")
    return dict(run_id=identifier, seed=run["seed"], treatment=run["treatment"], ticks=horizon, snapshots=snapshots,
                events=event_count, initial_cash=initial_cash, initial_stock=initial_stock, final_digest=digest,
                supplier_units=sum(delivered.values()), supplier_payments=supplier_payments, wages=wage_payments,
                retail_payments=retail_payments, config_hash=hash_config)


def audit(database, result, destination):
    require(result["status"] == "completed" and result["completed_runs"] == result["total_runs"] == 60, "incomplete batch")
    require(result["replicates"] == 10 and set(result["treatments"]) == set(TREATMENTS) and len(result["pairs"]) == 30, "wrong batch design")
    paired, summaries, audits = [], [], []
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        require(connection.execute("PRAGMA quick_check").fetchone()[0] == "ok" and not list(connection.execute("PRAGMA foreign_key_check")), "SQLite integrity")
        require(connection.execute("SELECT count(*) FROM experiment_batches").fetchone()[0] == 1, "wrong database")
        runs = {run["id"]: run for run in connection.execute("SELECT * FROM runs")}
        ids = [pair[key] for pair in result["pairs"] for key in ("baseline_id", "intervention_id")]
        require(len(set(ids)) == len(runs) == 60 and set(ids) == set(runs), "duplicate or missing run")
        for index, run in enumerate(runs.values(), 1):
            require(run["max_ticks"] == 720, "wrong horizon")
            audits.append(audit_run(connection, run))
            if index % 10 == 0:
                print(f"Audited {index}/60 runs", flush=True)
        for pair in result["pairs"]:
            left, right = pair["baseline_id"], pair["intervention_id"]
            require(runs[left]["seed"] == runs[right]["seed"] == pair["seed"] and runs[left]["treatment"] == "baseline" and
                    runs[right]["treatment"] == pair["treatment"], "invalid pair")
            match = connection.execute("SELECT count(*) FROM snapshots a JOIN snapshots b USING(tick,core_digest) "
                                       "WHERE a.run_id=? AND b.run_id=? AND a.tick BETWEEN 0 AND 168", (left, right)).fetchone()[0]
            require(match == 169 and pair["pre_equal"] is True, f"pre-period mismatch {left}/{right}")
            finals = [json.loads(connection.execute("SELECT data_json FROM metrics WHERE run_id=? AND tick=720", (key,)).fetchone()[0]) for key in (left, right)]
            for metric, delta in pair["delta"].items():
                base, treated = (final[metric] for final in finals)
                require(base == pair["baseline"][metric] and treated == pair["intervention"][metric] and delta == round(treated - base, 4), "invalid paired outcome")
                paired.append(dict(treatment=pair["treatment"], seed=pair["seed"], baseline_id=left, intervention_id=right,
                                   pre_equal=True, metric=metric, baseline=base, intervention=treated, delta=delta))
    for treatment in TREATMENTS:
        require({pair["seed"] for pair in result["pairs"] if pair["treatment"] == treatment} == set(range(2026, 2036)), "wrong seeds")
        for metric, published in result["summary"][treatment].items():
            values = [row["delta"] for row in paired if row["metric"] == metric and row["treatment"] == treatment]
            require(len(values) == 10, "missing paired observation")
            mean, sd = statistics.mean(values), statistics.stdev(values)
            require(published == {"mean": round(mean, 4), "sd": round(sd, 4)}, "incorrect sample statistics")
            summaries.append(dict(treatment=treatment, metric=metric, pairs=10, mean_delta=mean, sample_sd=sd))
    for name, records in (("runs", audits), ("pairs", paired), ("summary", summaries)):
        with (destination / f"{name}.csv").open("x", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(records[0]))
            writer.writeheader()
            writer.writerows(records)
    with database.open("rb") as handle:
        checksum = hashlib.file_digest(handle, "sha256").hexdigest()
    totals = dict(runs=len(audits), pairs=len(result["pairs"]), equal_pre_period_ticks_per_pair=169,
                  simulated_hours=sum(run["ticks"] for run in audits), snapshots_audited=sum(run["snapshots"] for run in audits),
                  events_audited=sum(run["events"] for run in audits), database=database.name, database_sha256=checksum)
    with (destination / "report.json").open("x", encoding="utf-8") as handle:
        json.dump({"audit": totals, "batch": result, "runs": audits}, handle, indent=2, ensure_ascii=False, allow_nan=False)
    lines = ["# Harbor Town · 离线配对验收", "", f"批次 `{result['id']}` · 库 `{database.name}` · SHA-256 `{checksum}`。", "",
             f"60 个独立运行均完成 720 小时；30 对均通过 T0–T168（含两端）。逐一重算 {totals['snapshots_audited']:,} 份快照的核心摘要，对账 {totals['events_audited']:,} 条事件；货币、食物与逐户收支均相符。",
             "", "下表是 T720 的干预减基线差值，每项 10 对同 seed（2026–2035）；括号内为配对差的样本标准差。价格单位为分，销售与通勤为累计量。", "",
             "| 指标 | food_shortage | road_closure | new_shop |", "|---|---:|---:|---:|"]
    for metric in result["summary"][TREATMENTS[0]]:
        cells = [result["summary"][name][metric] for name in TREATMENTS]
        lines.append(f"| {metric} | " + " | ".join(f"{cell['mean']:+.4f} ({cell['sd']:.4f})" for cell in cells) + " |")
    lines.extend(["", "第 8–14 日食品和道路干预已于 T337 解除；T720 的零差不能证明干预期间无变化。固定人口、岗位及有限现金/库存的本机合成模型，非显著性检验或现实预测。", "",
                  "`pairs.csv` 是逐 seed 双组终值与差值，`summary.csv` 是未截断的均值及样本 SD；`runs.csv` 是逐运行审计。`report.json` 包含 API 批次结果与校验计数。"])
    with (destination / "SUMMARY.md").open("x", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    print(json.dumps(totals), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d-%H%M%S-%f")
    name = f"acceptance-final-{stamp}"
    database = ROOT / "data" / f"{name}.sqlite3"
    database.parent.mkdir(exist_ok=True)
    require(not database.exists(), f"refusing to reuse existing acceptance database: {database}")
    destination = ROOT / "experiments" / name
    destination.mkdir(parents=True, exist_ok=False)
    print(f"New database: {database}\nReports: {destination}", flush=True)
    with Runtime(database) as runtime:
        coordinator = ExperimentCoordinator(runtime)
        try:
            batch = coordinator.create(replicates=10, seed=2026, treatments=list(TREATMENTS), max_ticks=720)
            previous = -1
            while batch["status"] not in {"completed", "failed"}:
                if previous != batch["completed_runs"]:
                    previous = batch["completed_runs"]
                    print(f"{batch['id']}: {previous}/60 committed", flush=True)
                time.sleep(2)
                batch = coordinator.get(batch["id"])
            require(batch["status"] == "completed", f"batch {batch['id']}: {batch['error']}")
        finally:
            coordinator.close()
    audit(database, batch, destination)


if __name__ == "__main__":
    main()
