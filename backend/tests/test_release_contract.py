import asyncio
import json
import tomllib
from pathlib import Path

import httpx2

from atlas import __version__
from atlas.api import create_app

ROOT = Path(__file__).resolve().parents[2]


def test_release_version_is_exposed_by_api_and_health(tmp_path):
    app = create_app(tmp_path / "version.sqlite3", static_dir=tmp_path / "empty-dist")

    async def check():
        async with app.router.lifespan_context(app), httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://atlas.test"
        ) as client:
            health = await client.get("/healthz")
            assert health.json()["version"] == __version__
            assert app.version == __version__

    asyncio.run(check())


def test_all_release_manifests_share_the_runtime_version():
    project = tomllib.loads((ROOT / "backend" / "pyproject.toml").read_text(encoding="utf-8"))
    frontend = json.loads((ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
    lockfile = json.loads((ROOT / "frontend" / "package-lock.json").read_text(encoding="utf-8"))
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert project["project"]["version"] == frontend["version"] == lockfile["version"] == __version__
    assert f"## {__version__}" in changelog
