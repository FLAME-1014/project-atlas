import json
import sqlite3

import pytest

from atlas.cli import main


def test_cli_runs_a_seeded_world_and_exports_real_jsonl_events(tmp_path, capsys):
    result_file = tmp_path / "events.jsonl"
    database = tmp_path / "cli.sqlite3"

    main(["run", "--seed", "41", "--ticks", "12", "--database", str(database), "--events", str(result_file)])

    output = json.loads(capsys.readouterr().out)
    assert output["tick"] == 12
    assert output["population"] == 50
    assert output["llm_enabled"] is False
    assert output["scenario_id"] == "harbor_town_v001"
    assert output["population"] == 50
    events = [json.loads(line) for line in result_file.read_text(encoding="utf-8").splitlines()]
    assert events
    assert all({"id", "tick", "kind", "actor", "location", "summary", "data"} <= set(event) for event in events)


def test_cli_rejects_negative_ticks_without_writing_a_run(tmp_path):
    database = tmp_path / "invalid.sqlite3"

    with pytest.raises(SystemExit):
        main(["run", "--ticks", "-1", "--database", str(database)])
    assert not database.exists()


def test_cli_can_reopen_and_continue_a_real_run_without_changing_its_identity(tmp_path, capsys):
    database = tmp_path / "continued.sqlite3"

    main(["run", "--seed", "41", "--ticks", "4", "--max-ticks", "12", "--database", str(database)])
    first = json.loads(capsys.readouterr().out)
    main(["run", "--seed", "41", "--ticks", "4", "--max-ticks", "12", "--run-id", first["id"], "--database", str(database)])
    second = json.loads(capsys.readouterr().out)

    assert second["id"] == first["id"]
    assert second["tick"] == 8
    assert second["population"] == 50


def test_event_export_resumes_from_each_pages_domain_cursor(tmp_path, capsys, monkeypatch):
    from atlas.runtime import Runtime

    events = Runtime.events

    def bounded_page(runtime, run_id, after=0, limit=100):
        return events(runtime, run_id, after, min(7, limit))

    monkeypatch.setattr(Runtime, "events", bounded_page)
    database, output = tmp_path / "export.sqlite", tmp_path / "events.jsonl"
    main(["run", "--max-ticks", "720", "--ticks", "20", "--database", str(database), "--events", str(output)])
    run = json.loads(capsys.readouterr().out)
    with sqlite3.connect(database) as reader:
        expected = [row[0] for row in reader.execute("SELECT event_id FROM events WHERE run_id=? ORDER BY cursor", (run['id'],))]
    assert len(expected) > 7
    assert [json.loads(line)["id"] for line in output.read_text(encoding="utf-8").splitlines()] == expected
    assert run["exported_events"] == len(expected)
