import time

import pytest

from atlas.experiments import ExperimentCoordinator
from atlas.runtime import Runtime


def _wait(coordinator, batch_id, timeout=180):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        batch = coordinator.get(batch_id)
        if batch["status"] in {"completed", "failed", "stopped"}:
            return batch
        time.sleep(0.01)
    return coordinator.get(batch_id)


def test_seeded_pair_completes_both_runs_and_reports_hand_computed_sample_sd(tmp_path):
    runtime = Runtime(tmp_path / "paired.sqlite3")
    coordinator = ExperimentCoordinator(runtime)
    try:
        created = coordinator.create(replicates=2, seed=73, treatments=["food_shortage"], max_ticks=720)
        result = _wait(coordinator, created["id"])

        assert result["status"] == "completed"
        assert result["completed_runs"] == 4
        assert len(result["pairs"]) == 2
        assert all(item["pre_equal"] is True for item in result["pairs"])
        deltas = [item["delta"]["sales_units"] for item in result["pairs"]]
        assert result["summary"]["food_shortage"]["sales_units"]["mean"] == sum(deltas) / 2
        assert result["summary"]["food_shortage"]["sales_units"]["sd"] == round(
            ((deltas[0] - deltas[1]) ** 2 / 2) ** 0.5, 4
        )
        assert all(runtime.get(item[key])["status"] == "completed" for item in result["pairs"] for key in ("baseline_id", "intervention_id"))
    finally:
        coordinator.close()
        runtime.close()


def test_invalid_treatment_and_replication_counts_do_not_create_batches(tmp_path):
    runtime = Runtime(tmp_path / "reject.sqlite3")
    coordinator = ExperimentCoordinator(runtime)
    try:
        with pytest.raises(ValueError):
            coordinator.create(replicates=0)
        with pytest.raises(ValueError):
            coordinator.create(replicates=1, treatments=["unrestricted_code"])
        with pytest.raises(ValueError):
            coordinator.create(replicates=1, treatments=["baseline"])
        assert coordinator.list() == []
    finally:
        coordinator.close()
        runtime.close()
