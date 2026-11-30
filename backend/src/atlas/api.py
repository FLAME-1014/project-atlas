"""Typed local HTTP API and resumable event stream for Harbor Town."""

from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from . import __version__
from .experiments import ExperimentCoordinator
from .runtime import DEFAULT_DB, Runtime


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RunRequest(StrictModel):
    seed: int = Field(default=2026, ge=0)
    scenario_id: Literal["harbor_town_v001"] = "harbor_town_v001"
    treatment: Literal["baseline", "food_shortage", "road_closure", "new_shop"] = "baseline"
    max_ticks: int = Field(default=720, ge=1, le=720)


class AdvanceRequest(StrictModel):
    ticks: int = Field(default=1, ge=1, le=720)


class ExperimentRequest(StrictModel):
    replicates: int = Field(default=10, ge=1, le=20)
    seed: int = Field(default=2026, ge=0)
    max_ticks: Literal[720] = 720
    treatments: list[Literal["food_shortage", "road_closure", "new_shop"]] = Field(
        default_factory=lambda: ["food_shortage", "road_closure", "new_shop"], min_length=1, max_length=3
    )


def create_app(
    database_path: str | Path | None = None, *, static_dir: str | Path | None = None
) -> FastAPI:
    path = Path(database_path or os.environ.get("ATLAS_DB", DEFAULT_DB))
    path.parent.mkdir(parents=True, exist_ok=True)
    runtime = Runtime(path)
    experiments = ExperimentCoordinator(runtime)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            experiments.close()
            runtime.close()

    app = FastAPI(title="Project ATLAS — Harbor Town", version=__version__, lifespan=lifespan)
    app.state.runtime = runtime
    app.state.experiments = experiments

    @app.exception_handler(KeyError)
    async def not_found(_request: Request, exc: KeyError):
        return JSONResponse(status_code=404, content={"detail": str(exc.args[0])})

    @app.exception_handler(ValueError)
    async def invalid_input(_request: Request, exc: ValueError):
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(RuntimeError)
    async def invalid_state(_request: Request, exc: RuntimeError):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.get("/healthz")
    def health():
        return {"status": "ok", "service": "harbor-town", "version": __version__, "llm_enabled": False}

    @app.get("/api/v1/runs")
    def list_runs():
        return {"items": runtime.runs()}

    @app.post("/api/v1/runs", status_code=201)
    def create_run(request: RunRequest):
        return runtime.create(**request.model_dump())

    @app.get("/api/v1/runs/{run_id}")
    def get_run(run_id: str):
        return runtime.get(run_id)

    @app.get("/api/v1/runs/{run_id}/state")
    def get_state(run_id: str, tick: int | None = Query(default=None, ge=0)):
        return runtime.state(run_id, tick)

    @app.get("/api/v1/runs/{run_id}/agents")
    def get_agents(
        run_id: str,
        tick: int | None = Query(default=None, ge=0),
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=50, ge=1, le=200),
    ):
        agents = runtime.agents(run_id, tick)
        return {"items": agents[offset : offset + limit]}

    @app.get("/api/v1/runs/{run_id}/agents/{agent_id}")
    def get_agent(run_id: str, agent_id: str, tick: int | None = Query(default=None, ge=0)):
        match = next((resident for resident in runtime.agents(run_id, tick) if resident["id"] == agent_id), None)
        if match is None:
            raise KeyError(agent_id)
        return match

    @app.get("/api/v1/runs/{run_id}/metrics")
    def get_metrics(run_id: str, after: int = Query(default=-1, ge=-1), limit: int = Query(default=100, ge=1, le=1000)):
        return {"items": runtime.metrics(run_id, after, limit)}

    @app.get("/api/v1/runs/{run_id}/events")
    def get_events(run_id: str, after: int = Query(default=0, ge=0), limit: int = Query(default=100, ge=1, le=250),
                   before: int | None = Query(default=None, ge=1), through_tick: int | None = Query(default=None, ge=0),
                   order: Literal["asc", "desc"] = "asc"):
        return {"items": runtime.events(run_id, after, limit, before=before, through_tick=through_tick, order=order)}

    @app.post("/api/v1/runs/{run_id}/advance")
    def advance(run_id: str, request: AdvanceRequest):
        current = runtime.get(run_id)
        if experiments.owns_run(run_id):
            raise RuntimeError("experiment-managed runs cannot be advanced manually")
        if current["status"] not in {"paused", "running"}:
            raise RuntimeError(f"run is {current['status']}")
        result = runtime.advance(run_id, ticks=request.ticks)
        return result

    def control(run_id: str, command: str):
        if experiments.owns_run(run_id):
            raise RuntimeError("experiment-managed runs cannot be controlled manually")
        if command == "resume":
            return runtime.resume(run_id)
        if command == "pause":
            return runtime.pause(run_id)
        return runtime.stop(run_id)

    for command in ("resume", "pause", "stop"):
        app.add_api_route(
            f"/api/v1/runs/{{run_id}}/{command}", lambda run_id, _command=command: control(run_id, _command),
            methods=["POST"], name=f"control_run_{command}",
        )

    @app.get("/api/v1/stream")
    async def event_stream(
        request: Request,
        run_id: str | None = None,
        after: int = Query(default=0, ge=0),
        limit: int = Query(default=100, ge=1, le=1000),
        once: bool = False,
    ):
        cursor_text = request.headers.get("last-event-id")
        if cursor_text:
            try:
                cursor = int(cursor_text)
            except ValueError:
                raise HTTPException(status_code=422, detail="Last-Event-ID must be a non-negative integer") from None
            if cursor < 0:
                raise HTTPException(status_code=422, detail="Last-Event-ID must be a non-negative integer")
            after = max(after, cursor)
        if run_id is not None:
            runtime.get(run_id)

        async def generate():
            cursor = after
            heartbeat = time.monotonic()
            while not await request.is_disconnected():
                messages = await asyncio.to_thread(runtime.stream, cursor, limit, run_id)
                for message in messages:
                    cursor = int(message["cursor"])
                    yield f"id: {cursor}\ndata: {json.dumps(message, ensure_ascii=False, separators=(',', ':'))}\n\n"
                if once:
                    return
                if time.monotonic() - heartbeat >= 15:
                    yield ": connected\n\n"
                    heartbeat = time.monotonic()
                await asyncio.sleep(0.25)

        return StreamingResponse(
            generate(), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
        )

    @app.get("/api/v1/experiments")
    def list_experiments():
        return {"items": experiments.list()}

    @app.post("/api/v1/experiments", status_code=202)
    def create_experiment(request: ExperimentRequest):
        batch = experiments.create(**request.model_dump())
        return batch

    @app.get("/api/v1/experiments/{batch_id}")
    def get_experiment(batch_id: str):
        return experiments.get(batch_id)

    @app.get("/api/v1/experiments/{batch_id}/export")
    def export_experiment(batch_id: str, format: Literal["json", "csv"] = "json"):
        from .operations import ReportNotReady, export_experiment_report

        try:
            payload = export_experiment_report(runtime, experiments, batch_id, format)
        except ReportNotReady as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        media_type = "application/json" if format == "json" else "text/csv; charset=utf-8"
        filename = f"{batch_id}.{format}"
        return Response(
            content=payload,
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    build = Path(static_dir) if static_dir is not None else Path(__file__).resolve().parents[3] / "frontend" / "dist"
    if build.is_dir() and (build / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=build / "assets", check_dir=False), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def app_index(path: str):
            if path == "api" or path.startswith("api/"):
                raise HTTPException(status_code=404)
            requested = (build / path).resolve()
            try:
                requested.relative_to(build.resolve())
            except ValueError:
                raise HTTPException(status_code=404) from None
            if not requested.is_file():
                return FileResponse(build / "index.html", media_type="text/html")
            media = mimetypes.guess_type(requested.name)[0]
            return FileResponse(requested, media_type=media)

    return app

