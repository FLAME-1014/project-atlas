import time

import pytest

from atlas.experiments import ExperimentCoordinator
from atlas.runtime import Runtime


def test_only_one_live_coordinator_owns_a_database_batch(tmp_path):
    database = tmp_path / "owner.sqlite"
    runtime = Runtime(database)
    first = ExperimentCoordinator(runtime)
    batch = first.create(replicates=1, seed=19, treatments=["new_shop"], max_ticks=169)
    second = ExperimentCoordinator(runtime)
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            result = first.get(batch["id"])
            if result["status"] == "completed":
                break
            if result["status"] == "failed":
                pytest.fail(f"coordinator failed its owned batch: {result['error']}")
            time.sleep(0.01)

        result = first.get(batch["id"])
        assert result["status"] == "completed", result
        assert result["completed_runs"] == result["total_runs"] == 2
        assert len(result["pairs"]) == 1
        assert "delta" in result["pairs"][0]
        assert first.get(batch["id"])["progress_percent"] == 100.0
    finally:
        second.close()
        first.close()
        runtime.close()
