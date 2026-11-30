import json
import socket
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path
from urllib.request import urlopen

from atlas.runtime import Runtime

ROOT = Path(__file__).resolve().parents[2]


def run_script(name, *arguments, cwd=ROOT, check=True, timeout=30):
    with tempfile.TemporaryFile() as stdout_file, tempfile.TemporaryFile() as stderr_file:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "scripts" / name), *map(str, arguments)],
            cwd=cwd,
            stdout=stdout_file,
            stderr=stderr_file,
            timeout=timeout,
            check=False,
        )
        stdout_file.seek(0)
        stderr_file.seek(0)
        result.stdout = stdout_file.read().decode("utf-8", errors="replace")
        result.stderr = stderr_file.read().decode("utf-8", errors="replace")
    if check and result.returncode:
        raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
    return result


def test_install_and_start_check_only_validate_local_release_configuration():
    install = run_script("install.ps1", "-CheckOnly")
    start = run_script("start.ps1", "-CheckOnly", "-ApiPort", "19765")
    assert "Prerequisites OK" in install.stdout
    assert "127.0.0.1:19765" in start.stdout


def test_backup_script_uses_the_callers_relative_paths(tmp_path):
    source = tmp_path / "local.sqlite3"
    with Runtime(source) as runtime:
        run = runtime.create(max_ticks=2)
        runtime.advance(run["id"])
    destination = tmp_path / "operator-backup.sqlite3"
    result = run_script("backup.ps1", "-CheckOnly", "-Database", source.name,
                        "-Destination", destination.name, cwd=tmp_path)
    assert "Backup configuration OK" in result.stdout
    assert destination.exists() is False
    run_script("backup.ps1", "-Database", source.name, "-Destination", destination.name, cwd=tmp_path)
    with Runtime(destination) as restored:
        assert restored.get(run["id"])["tick"] == 1
        assert restored.advance(run["id"])["status"] == "completed"
    refused = run_script("backup.ps1", "-Database", source.name, "-Destination", destination.name,
                         cwd=tmp_path, check=False)
    assert refused.returncode != 0
    assert "Refusing to overwrite" in refused.stderr


def test_cli_database_inspect_is_read_only_for_legacy_fixture(tmp_path):
    source = tmp_path / "legacy #1.sqlite3"
    with Runtime(source) as runtime:
        runtime.create(max_ticks=1)
    with closing(sqlite3.connect(source)) as connection:
        connection.execute("DROP TABLE atlas_meta")
        connection.execute("PRAGMA journal_mode=DELETE")
    before = source.read_bytes()
    output = subprocess.run(
        ["uv", "run", "--locked", "python", "-m", "atlas.cli", "db", "inspect", "--database", str(source)],
        cwd=ROOT / "backend",
        capture_output=True,
        text=True,
        errors="replace",
        check=True,
    )
    report = json.loads(output.stdout)
    assert report["quick_check"] == "ok"
    assert report["run_count"] == 1
    assert report["schema_version"] == 0
    assert source.read_bytes() == before
    assert list(tmp_path.iterdir()) == [source]


def test_cli_db_inspect_never_creates_a_missing_path(tmp_path):
    database = tmp_path / "missing.sqlite3"
    result = subprocess.run(
        ["uv", "run", "--locked", "atlas", "db", "inspect", "--database", str(database)],
        cwd=ROOT / "backend",
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    )
    assert result.returncode != 0
    assert not database.exists()


def test_start_script_rejects_an_existing_database_before_starting_services(tmp_path):
    database = tmp_path / "existing.sqlite3"
    original = b"do not truncate"
    database.write_bytes(original)
    result = run_script("start.ps1", "-Database", str(database), "-CheckOnly", "-DevFrontend", check=False)
    assert result.returncode != 0
    assert "Database validation failed" in result.stderr
    assert database.read_bytes() == original


def test_start_script_validates_existing_sqlite_from_backend_project_root(tmp_path):
    database = tmp_path / "operator.sqlite3"
    with Runtime(database):
        pass
    before = database.read_bytes()
    result = run_script("start.ps1", "-Database", database, "-CheckOnly", "-DevFrontend", cwd=tmp_path)
    assert "Start configuration OK" in result.stdout
    assert database.read_bytes() == before


def test_start_script_waits_for_production_api_health_and_reports_stop_command(tmp_path):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    database = tmp_path / "production.sqlite3"
    result = run_script("start.ps1", "-Database", database, "-ApiPort", port, cwd=tmp_path, timeout=45)
    assert f"127.0.0.1:{port}" in result.stdout
    api_pid = int(next(line.split()[2].rstrip(":") for line in result.stdout.splitlines() if line.startswith("API PID ")))
    try:
        with urlopen(f"http://127.0.0.1:{port}/healthz", timeout=5) as response:
            health = json.load(response)
        assert health["status"] == "ok"
        assert health["version"] == "0.1.0"
    finally:
        stopped = run_script("stop.ps1", "-ProcessIds", api_pid, check=False)
        assert stopped.returncode == 0


def test_stop_script_terminates_only_the_requested_process(tmp_path):
    child = subprocess.Popen(
        ["node", "-e", "setTimeout(() => {}, 30000)"],
        cwd=tmp_path,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        run_script("stop.ps1", "-ProcessIds", child.pid)
        assert child.wait(timeout=5) != 0
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
