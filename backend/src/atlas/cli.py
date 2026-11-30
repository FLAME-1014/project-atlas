"""Command-line access to the exact same world used by the dashboard."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from .experiments import ExperimentCoordinator
from .operations import backup_database, checkpoint_database, inspect_database
from .runtime import DEFAULT_DB, Runtime


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="atlas", description="推进、观察和回放 Harbor Town 仿真。")
    subcommands = parser.add_subparsers(dest="command", required=True)
    run = subcommands.add_parser("run", help="新建或继续可复现的仿真运行")
    run.add_argument("--database", default=DEFAULT_DB, help="本地 SQLite 数据库路径")
    run.add_argument("--seed", type=int, default=2026, help="世界种子")
    run.add_argument("--ticks", type=int, default=720, help="最多前进的模拟小时数")
    run.add_argument("--max-ticks", type=int, default=None, help="创建世界时的模拟小时上限；恢复已有运行必须与原值一致")
    run.add_argument("--scenario", default="harbor_town_v001", help="版本化场景")
    run.add_argument("--treatment", choices=("baseline", "food_shortage", "road_closure", "new_shop"), default="baseline")
    run.add_argument("--run-id", default=None, help="恢复已有运行")
    run.add_argument("--events", default=None, help="可选 JSONL 事件输出路径")
    list_runs = subcommands.add_parser("list", help="列出真实运行记录")
    list_runs.add_argument("--database", default=DEFAULT_DB)
    status = subcommands.add_parser("status", help="检查某次真实运行")
    status.add_argument("run_id")
    status.add_argument("--database", default=DEFAULT_DB)
    experiment_parser = subcommands.add_parser("experiment", help="创建或查询真实配对实验批次")
    experiment_commands = experiment_parser.add_subparsers(dest="experiment_command", required=True)
    create_batch = experiment_commands.add_parser("create", help="提交本地实验任务并马上返回")
    create_batch.add_argument("--database", default=DEFAULT_DB)
    create_batch.add_argument("--seed", type=int, default=2026)
    create_batch.add_argument("--replicates", type=int, default=10)
    create_batch.add_argument("--max-ticks", "--ticks", type=int, default=720)
    create_batch.add_argument("--treatments", nargs="+", choices=("food_shortage", "road_closure", "new_shop"), default=("food_shortage", "road_closure", "new_shop"))
    get_batch = experiment_commands.add_parser("status", help="检查持久化的配对实验")
    get_batch.add_argument("batch_id")
    get_batch.add_argument("--database", default=DEFAULT_DB)
    list_batches = experiment_commands.add_parser("list", help="列出可续跑的研究批次")
    list_batches.add_argument("--database", default=DEFAULT_DB)
    database_parser = subcommands.add_parser("db", help="检查、checkpoint 或备份本地 SQLite")
    database_commands = database_parser.add_subparsers(dest="database_command", required=True)
    for command in ("inspect", "checkpoint"):
        operation = database_commands.add_parser(command)
        operation.add_argument("--database", default=DEFAULT_DB)
    backup = database_commands.add_parser("backup")
    backup.add_argument("--database", default=DEFAULT_DB)
    backup.add_argument("destination")
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    args = _parser().parse_args(list(argv) if argv is not None else None)
    if args.command == "run" and args.ticks < 0:
        _parser().error("--ticks must be non-negative")
    if args.command == "run" and args.max_ticks is not None and not 1 <= args.max_ticks <= 720:
        _parser().error("--max-ticks must be between 1 and 720")
    database = Path(args.database).expanduser()
    if args.command == "db":
        if args.database_command == "inspect":
            result = inspect_database(database)
        elif args.database_command == "checkpoint":
            result = checkpoint_database(database)
        else:
            result = backup_database(database, args.destination)
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        return
    database.parent.mkdir(parents=True, exist_ok=True)
    with Runtime(database) as runtime:
        if args.command == "list":
            print(json.dumps({"items": runtime.runs()}, ensure_ascii=False))
            return
        if args.command == "status":
            run = runtime.get(args.run_id)
            run["state"] = runtime.state(args.run_id)
            run["metrics"] = runtime.metrics(args.run_id, max(-1, run["tick"] - 1), 2)
            run["timings"] = runtime.timings(args.run_id)
            print(json.dumps(run, ensure_ascii=False))
            return

        if args.command == "experiment":
            coordinator = ExperimentCoordinator(runtime, start_worker=False)
            try:
                if args.experiment_command == "create":
                    batch = coordinator.create(
                        seed=args.seed, replicates=args.replicates, treatments=args.treatments,
                        max_ticks=args.max_ticks,
                    )
                elif args.experiment_command == "status":
                    batch = coordinator.get(args.batch_id)
                else:
                    batch = {"items": coordinator.list()}
                print(json.dumps(batch, ensure_ascii=False, separators=(",", ":")))
            finally:
                coordinator.close()
            return

        if args.run_id:
            try:
                run = runtime.get(args.run_id)
            except KeyError:
                raise SystemExit(f"run {args.run_id!r} does not exist") from None
            if run["seed"] != args.seed or run["scenario_id"] != args.scenario or run["treatment"] != args.treatment:
                raise SystemExit("restore requires the original seed, scenario, and treatment")
            if args.max_ticks is not None and run["max_ticks"] != args.max_ticks:
                raise SystemExit("restore requires the original --max-ticks value")
        else:
            if args.ticks == 0:
                _parser().error("a new run requires at least one tick")
            run = runtime.create(
                seed=args.seed, scenario_id=args.scenario, treatment=args.treatment,
                max_ticks=args.max_ticks or max(1, args.ticks),
            )
        if args.ticks:
            if run["status"] == "running":
                runtime.pause(run["id"])
            run = runtime.advance(run["id"], min(args.ticks, max(0, run["max_ticks"] - run["tick"]))) if run["tick"] < run["max_ticks"] else runtime.get(run["id"])
        event_count = 0
        if args.events:
            destination = Path(args.events).expanduser()
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open("w", encoding="utf-8", newline="\n") as handle:
                cursor = 0
                while page := runtime.events(run["id"], after=cursor, limit=250):
                    for event in page:
                        handle.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")
                    event_count += len(page)
                    cursor = page[-1]["cursor"]
        metrics = runtime.metrics(run["id"], after=run["tick"] - 1, limit=1)
        state = runtime.state(run["id"])
        print(json.dumps({
            "id": run["id"], "seed": run["seed"], "scenario_id": run["scenario_id"],
            "treatment": run["treatment"], "tick": run["tick"], "status": run["status"],
            "population": metrics[-1].get("population", 0) if metrics else 0,
            "districts": len(state["districts"]),
            "residents": runtime.get(run["id"])["manifest"]["population"],
            "llm_enabled": False, "metrics": metrics[-1] if metrics else {},
            "exported_events": event_count, "database": str(database.resolve()),
        }, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()

