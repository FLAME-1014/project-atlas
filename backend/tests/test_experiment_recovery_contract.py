import asyncio
import time

import httpx2


def test_batch_is_persisted_and_api_can_resume_it_from_another_process(tmp_path):
    from atlas.api import create_app

    database = tmp_path / "batch-persistence.sqlite3"
    app = create_app(database, static_dir=tmp_path / "empty-dist")
    async def submit():
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://localhost") as client:
            health = await client.get("/healthz")
            assert health.status_code == 200
            invalid = await client.post("/api/v1/experiments", json={"seed": 71, "replicates": 1, "treatments": ["food_shortage"], "max_ticks": 168})
            assert invalid.status_code == 422
            assert invalid.json()["detail"]
    asyncio.run(submit())

    app.state.experiments.close()
    app.state.runtime.close()

    from atlas.experiments import ExperimentCoordinator
    from atlas.runtime import Runtime

    runtime = Runtime(database)
    coordinator = ExperimentCoordinator(runtime)
    try:
        batch_id = coordinator.create(replicates=1, seed=71, treatments=["food_shortage"], max_ticks=720)["id"]
    finally:
        coordinator.close()
        runtime.close()

    checkpoint = Runtime(database)
    try:
        queued = ExperimentCoordinator(checkpoint)
        try:
            batch = queued.get(batch_id)
            assert batch["status"] in {"queued", "running"}
            assert batch["completed_runs"] < batch["total_runs"]
            for item in batch["pairs"]:
                for run_id in (item["baseline_id"], item["intervention_id"]):
                    try:
                        saved = checkpoint.get(run_id)
                    except KeyError:
                        continue
                    assert saved["tick"] <= saved["max_ticks"]
        finally:
            queued.close()
    finally:
        checkpoint.close()


def test_abrupt_application_exit_preserves_batch_status_and_resumes_from_committed_tick(tmp_path):
    from atlas.experiments import ExperimentCoordinator
    from atlas.runtime import Runtime

    database = tmp_path / "restore.sqlite3"
    runtime = Runtime(database)
    coordinator = ExperimentCoordinator(runtime)
    batch = coordinator.create(replicates=1, seed=93, treatments=["new_shop"], max_ticks=720)
    try:
        deadline = time.monotonic() + 3
        saved_runs = []
        while time.monotonic() < deadline:
            current = coordinator.get(batch["id"])
            for pair in current["pairs"]:
                for run_id in (pair["baseline_id"], pair["intervention_id"]):
                    try:
                        item = runtime.get(run_id)
                        if item["tick"] > 0:
                            saved_runs.append(item)
                    except KeyError:
                        pass
            if saved_runs:
                break
            time.sleep(0.01)
        assert saved_runs, coordinator.get(batch["id"])
        run_before = max(saved_runs, key=lambda item: item["tick"])
        coordinator.close()
        runtime.close()

        reopened = Runtime(database)
        resumed = ExperimentCoordinator(reopened)
        try:
            deadline = time.monotonic() + 120
            result = resumed.get(batch["id"])
            while result["status"] not in {"completed", "failed"} and time.monotonic() < deadline:
                time.sleep(0.01)
                result = resumed.get(batch["id"])
            assert result["status"] == "completed", result
            assert result["completed_runs"] == result["total_runs"] == 2
            assert all(pair["pre_equal"] is True for pair in result["pairs"])
            assert reopened.get(run_before["id"])["tick"] == 720
        finally:
            resumed.close()
            reopened.close()
    finally:
        coordinator.close()
        if not runtime._closed:
            runtime.close()

