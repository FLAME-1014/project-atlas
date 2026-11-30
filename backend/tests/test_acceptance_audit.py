import sqlite3
import sys
from pathlib import Path

import pytest

from atlas.runtime import Runtime

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))


def test_offline_audit_reconciles_snapshots_and_detects_a_missing_supplier_credit(tmp_path):
    from acceptance import audit_run

    database = tmp_path / "audit.sqlite3"
    with Runtime(database) as runtime:
        run_id = runtime.create(seed=9, max_ticks=48)["id"]
        runtime.advance(run_id, 48)
    with sqlite3.connect(database) as connection:
        connection.row_factory = sqlite3.Row
        run = connection.execute("SELECT * FROM runs").fetchone()
        checks = audit_run(connection, run)
        assert checks["snapshots"] == 49 and checks["supplier_units"] > 0
        connection.execute("UPDATE events SET data_json=json_set(data_json,'$.payment',0) WHERE kind='inventory_changed'")
        with pytest.raises(ValueError, match="supplier"):
            audit_run(connection, run)
