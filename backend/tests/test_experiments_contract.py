import asyncio
import json

import httpx2


def test_batch_api_returns_paired_exploratory_treatment_results(tmp_path):
    from atlas.api import create_app

    asyncio.run(_check_batch_api(create_app, tmp_path))


async def _check_batch_api(create_app, tmp_path):
    app = create_app(tmp_path / "batch.sqlite3", static_dir=tmp_path / "empty-dist")
    async with app.router.lifespan_context(app), httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://atlas.test") as client:
        created = await client.post("/api/v1/experiments", json={"replicates": 1, "seed": 71, "treatments": ["food_shortage"], "max_ticks": 720})
        assert created.status_code == 202
        experiment_id = created.json()["id"]
        details = None
        for _ in range(3600):
            response = await client.get(f"/api/v1/experiments/{experiment_id}")
            assert response.status_code == 200
            details = response.json()
            if details["status"] in {"completed", "failed"}:
                break
            await asyncio.sleep(0.025)

        assert details is not None
        assert details["status"] == "completed", details
        assert details["completed_runs"] == details["total_runs"] == 2
        pair = details["pairs"][0]
        assert pair["treatment"] == "food_shortage"
        assert pair["seed"] == 71
        assert pair["pre_equal"] is True
        assert pair["baseline_id"] != pair["intervention_id"]
        assert "mean_hunger" in pair["delta"]
        assert set(details["summary"]["food_shortage"]["mean_hunger"]) == {"mean", "sd"}
        assert details["disclaimer"]


def test_create_run_and_inspect_api_state(tmp_path):
    from atlas.api import create_app

    asyncio.run(_check_create_run_and_inspect_api_state(create_app, tmp_path))


async def _check_create_run_and_inspect_api_state(create_app, tmp_path):
    app = create_app(tmp_path / "runs.sqlite3", static_dir=tmp_path / "empty-dist")
    async with app.router.lifespan_context(app), httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://atlas.test") as client:
        response = await client.post("/api/v1/runs", json={"seed": 2026, "max_ticks": 24})
        assert response.status_code == 201
        run = response.json()
        assert run["status"] == "paused"
        assert run["tick"] == 0
        assert run["manifest"]["llm_enabled"] is False
        state = await client.get(f"/api/v1/runs/{run['id']}/state")
        assert state.status_code == 200
        assert state.json()["tick"] == 0
        assert len(state.json()["districts"]) == 3
        agents = await client.get(f"/api/v1/runs/{run['id']}/agents?limit=5")
        assert agents.status_code == 200
        assert len(agents.json()["items"]) == 5
        advanced = await client.post(f"/api/v1/runs/{run['id']}/advance", json={"ticks": 6})
        assert advanced.status_code == 200
        assert advanced.json()["tick"] == 6
        historical = await client.get(f"/api/v1/runs/{run['id']}/state?tick=0")
        assert historical.json()["tick"] == 0
        assert (await client.get(f"/api/v1/runs/{run['id']}")).json()["tick"] == 6


def test_run_api_rejects_illegal_commands_and_unknown_runs(tmp_path):
    from atlas.api import create_app

    asyncio.run(_check_reject_invalid_commands(create_app, tmp_path))


async def _check_reject_invalid_commands(create_app, tmp_path):
    app = create_app(tmp_path / "invalid.sqlite3", static_dir=tmp_path / "empty-dist")
    async with app.router.lifespan_context(app), httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://atlas.test") as client:
        assert (await client.get("/api/v1/runs/missing")).status_code == 404
        assert (await client.post("/api/v1/runs", json={"seed": -1})).status_code == 422
        assert (await client.post("/api/v1/experiments", json={"replicates": 0})).status_code == 422
        assert (await client.post("/api/v1/experiments", json={"replicates": 1, "treatments": ["food_shortage"], "max_ticks": 719})).status_code == 422
        run = (await client.post("/api/v1/runs", json={"max_ticks": 24})).json()
        assert (await client.post(f"/api/v1/runs/{run['id']}/advance", json={"ticks": 0})).status_code == 422
        assert (await client.post(f"/api/v1/runs/{run['id']}/pause")).status_code == 200
        stopped = await client.post(f"/api/v1/runs/{run['id']}/stop")
        assert stopped.status_code == 200
        assert stopped.json()["status"] == "stopped"
        assert (await client.post(f"/api/v1/runs/{run['id']}/advance", json={"ticks": 1})).status_code == 409


def test_sse_returns_replayable_durable_cursor_and_named_run_filter(tmp_path):
    from atlas.api import create_app

    asyncio.run(_check_sse_replay(create_app, tmp_path))


def test_each_runs_last_event_page_and_interleaved_global_replay(tmp_path):
    from atlas.api import create_app

    app = create_app(tmp_path / "pages.sqlite3")

    async def check():
        async with app.router.lifespan_context(app), httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://localhost",
        ) as client:
            all_ids = [(await client.post("/api/v1/runs", json={"seed": seed})).json()["id"] for seed in (41, 42)]
            for identifier in all_ids:
                await client.post(f"/api/v1/runs/{identifier}/advance", json={"ticks": 24})
                url = f"/api/v1/runs/{identifier}/events"
                first = (await client.get(url, params={"after": 0, "limit": 7})).json()["items"]
                assert first[0]["cursor"] == 1
                recent = (await client.get(url, params={"order": "desc", "through_tick": 20, "limit": 7})).json()["items"]
                assert len(recent) == 7 and recent[0]["cursor"] > recent[-1]["cursor"] > 7
                assert all(event["tick"] <= 20 for event in recent)
                older = (await client.get(url, params={"order": "desc", "before": recent[-1]["cursor"], "limit": 7})).json()["items"]
                assert older[0]["cursor"] == recent[-1]["cursor"] - 1
            messages = []
            while True:
                response = await client.get("/api/v1/stream?limit=13&once=true", headers={
                    "Last-Event-ID": str(messages[-1]["cursor"] if messages else 0),
                })
                page = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
                if not page:
                    break
                messages.extend(page)
            assert [notice["cursor"] for notice in messages] == list(range(1, 51))
            for identifier in all_ids:
                assert [notice["tick"] for notice in messages if notice["run_id"] == identifier] == list(range(25))

    asyncio.run(check())


def test_completed_batch_exports_downloadable_json_and_pair_csv(tmp_path):
    from atlas.api import create_app

    app = create_app(tmp_path / "export.sqlite3")

    async def check():
        async with app.router.lifespan_context(app), httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://localhost",
        ) as client:
            queue = app.state.experiments
            batch = queue.create(replicates=1, seed=87, treatments=["road_closure"], max_ticks=169)
            pending = await client.get(f"/api/v1/experiments/{batch['id']}/export?format=csv")
            assert pending.status_code == 409
            completed = None
            for _ in range(1500):
                completed = queue.get(batch["id"])
                if completed["status"] in {"completed", "failed"}:
                    break
                await asyncio.sleep(0.02)
            assert completed["status"] == "completed", completed
            json_export = await client.get(f"/api/v1/experiments/{batch['id']}/export?format=json")
            assert json_export.status_code == 200
            assert json_export.headers["content-disposition"].endswith(f'"{batch["id"]}.json"')
            document = json_export.json()
            assert document["batch"]["status"] == "completed"
            assert document["audit"]["pair_count"] == 1
            csv_export = await client.get(f"/api/v1/experiments/{batch['id']}/export?format=csv")
            assert csv_export.status_code == 200
            assert csv_export.headers["content-type"].startswith("text/csv")
            lines = csv_export.text.splitlines()
            assert lines[0] == "treatment,seed,metric,baseline,intervention,delta,pre_equal"
            assert len(lines) == 12
            assert all(line.endswith(",True") for line in lines[1:])

    asyncio.run(check())


async def _check_sse_replay(create_app, tmp_path):
    app = create_app(tmp_path / "stream.sqlite3", static_dir=tmp_path / "empty-dist")
    async with app.router.lifespan_context(app), httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://atlas.test") as client:
        run = (await client.post("/api/v1/runs", json={"seed": 7, "max_ticks": 24})).json()
        await client.post(f"/api/v1/runs/{run['id']}/advance", json={"ticks": 3})
        replay = await client.get(f"/api/v1/stream?run_id={run['id']}&after=0&limit=100&once=true")
        assert replay.status_code == 200
        assert replay.headers["content-type"].startswith("text/event-stream")
        frame = next(line for line in replay.text.splitlines() if line.startswith("data: "))
        body = json.loads(frame[6:])
        assert body["run_id"] == run["id"]
        assert body["tick"] == 0
        first_cursor = body["cursor"]
        resumed = await client.get(
            "/api/v1/stream?run_id={}&after=0&limit=100&once=true".format(run["id"]),
            headers={"Last-Event-ID": str(first_cursor)},
        )
        assert resumed.status_code == 200
        assert all(
            int(line.split(":", 1)[1].strip()) > first_cursor
            for line in resumed.text.splitlines()
            if line.startswith("id:")
        )
