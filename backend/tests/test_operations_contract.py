import hashlib
import sqlite3
from contextlib import closing

import pytest

from atlas.operations import backup_database, checkpoint_database, inspect_database
from atlas.runtime import Runtime


def test_database_inspection_reports_metadata_and_integrity(tmp_path):
    database = tmp_path / "inspect.sqlite3"
    with Runtime(database) as runtime:
        runtime.create(seed=3, max_ticks=2)
    report = inspect_database(database)
    assert report["schema_version"] == 1
    assert report["application_version"] == "0.1.0"
    assert report["quick_check"] == "ok"
    assert report["foreign_key_violations"] == []
    assert report["run_count"] == 1
    assert report["batch_count"] == 0
    assert report["database_bytes"] > 0


def test_checkpoint_and_backup_are_safe_and_reproducible(tmp_path):
    database = tmp_path / "source.sqlite3"
    backup = tmp_path / "backup.sqlite3"
    with Runtime(database) as runtime:
        run = runtime.create(seed=5, max_ticks=2)
        runtime.advance(run["id"], 2)
    before = inspect_database(database)
    checkpoint = checkpoint_database(database)
    assert checkpoint["wal_bytes_before"] >= checkpoint["wal_bytes_after"]
    result = backup_database(database, backup)
    assert result["destination"] == str(backup.resolve())
    assert result["sha256"] == hashlib.sha256(backup.read_bytes()).hexdigest()
    assert inspect_database(backup)["quick_check"] == "ok"
    assert inspect_database(database)["run_count"] == before["run_count"]
    with pytest.raises(FileExistsError):
        backup_database(database, backup)


def test_backup_rejects_same_path_and_does_not_mutate_source(tmp_path):
    database = tmp_path / "same.sqlite3"
    with Runtime(database):
        pass
    with pytest.raises(ValueError, match="different"):
        backup_database(database, database)
    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA quick_check").fetchone()[0] == "ok"


def test_future_schema_cannot_be_downgraded(tmp_path):
    database = tmp_path / "future.sqlite3"
    with Runtime(database):
        pass
    with closing(sqlite3.connect(database, isolation_level=None)) as connection:
        connection.execute("UPDATE atlas_meta SET value='99' WHERE key='schema_version'")
        connection.execute("PRAGMA journal_mode=DELETE")
    before = database.read_bytes()
    with pytest.raises(ValueError, match="schema"):
        Runtime(database)
    assert database.read_bytes() == before


def test_foreign_database_is_not_adopted(tmp_path):
    database = tmp_path / "other.sqlite3"
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("CREATE TABLE other(id INTEGER)")
    before = database.read_bytes()
    with pytest.raises(ValueError, match="schema"):
        Runtime(database)
    assert database.read_bytes() == before


def test_existing_acceptance_database_is_never_opened_for_writing(tmp_path):
    database = tmp_path / "acceptance-fixture.sqlite3"
    with Runtime(tmp_path / "ordinary.sqlite3") as runtime:
        run = runtime.create(max_ticks=1)
        runtime.advance(run["id"])
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE fixture(value TEXT)")
    before = database.read_bytes()
    with pytest.raises(RuntimeError, match="immutable"):
        Runtime(database)
    assert database.read_bytes() == before
