"""FastAPI app factory. The engine is passed in, so tests can use a fake one."""

import asyncio
import contextlib
import logging
import math
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator
from starlette.concurrency import run_in_threadpool

from api.dialog import FileDialog
from api.framing import encode_frame
from api.runs import RunManager
from api.security import LocalOnly
from api.store import Store
from api.videos import VideoLibrary
from schemas.live import (
    CalibrationPoint,
    CalibrationResult,
    CourtPointDef,
    IdentityClick,
    RunConfig,
    RunResult,
    RunState,
    VideoInfo,
)

log = logging.getLogger(__name__)

BUILD_HINT = (
    "The web page has not been built yet. In the project folder run:\n"
    "    cd web\n    npm install\n    npm run build\n"
)
# The browser itself then refuses anything remote: no CDN fonts, scripts or requests.
PAGE_POLICY = (
    "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
    "connect-src 'self'; frame-ancestors 'none'"
)


class OpenRequest(BaseModel):
    path: str


class CalibrationRequest(BaseModel):
    points: list[CalibrationPoint]
    confirmed: bool = False


class SavedCalibration(BaseModel):
    points: list[CalibrationPoint]
    result: CalibrationResult
    confirmed: bool


class RunRequest(BaseModel):
    config: RunConfig
    identity: IdentityClick


class CorrectionRequest(BaseModel):
    from_s: float = Field(ge=0, allow_inf_nan=False)
    to_s: float | None = Field(default=None, allow_inf_nan=False)  # None means to the end

    @model_validator(mode="after")
    def _in_order(self) -> "CorrectionRequest":
        if self.to_s is not None and self.to_s <= self.from_s:
            raise ValueError("The end of the stretch must be after its start.")
        return self


class PauseOrigin(BaseModel):
    by_user: bool


class Page(StaticFiles):
    async def get_response(self, path: str, scope: Any) -> Response:
        response = await super().get_response(path, scope)
        response.headers["Content-Security-Policy"] = PAGE_POLICY
        return response


def create_app(engine: Any, data_dir: Path, web_dist: Path | None = None) -> FastAPI:
    """``engine`` provides the functions and ``LiveRun`` of the PLAN.md contract."""
    store = Store(data_dir)
    library = VideoLibrary(engine, store)
    runs = RunManager(engine, store)
    dialog = FileDialog()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        dialog.close()
        await run_in_threadpool(runs.shutdown)

    # The interactive docs load scripts from a CDN, so they are switched off.
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(LocalOnly)
    app.state.runs = runs
    app.state.dialog = dialog

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, error: RequestValidationError) -> JSONResponse:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in e['loc'][1:])}: {e['msg']}" for e in error.errors()
        )
        return JSONResponse({"detail": f"Invalid request. {problems}"}, 422)

    @app.exception_handler(Exception)
    async def unexpected(_: Request, error: Exception) -> JSONResponse:
        log.error("Request failed", exc_info=error)
        return JSONResponse({"detail": f"Something went wrong: {error}"}, 500)

    # Plain ``def`` handlers run in a worker thread, so engine calls never block the loop.

    @app.get("/api/videos")
    def list_videos() -> list[VideoInfo]:
        return library.list()

    @app.post("/api/videos/open")
    def open_video(body: OpenRequest) -> VideoInfo:
        return library.open_path(body.path)

    @app.post("/api/videos/browse")
    def browse(request: Request) -> VideoInfo | None:
        # A plain cross-site form cannot send this content type; fetch needs a preflight for it.
        content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if content_type != "application/json":
            raise HTTPException(415, "This request must be sent as JSON.")
        path = dialog.choose()
        return library.open_path(path) if path else None

    @app.post("/api/videos/upload")
    async def upload_video(name: str, request: Request) -> VideoInfo:
        return await library.upload(name, request.stream())

    @app.get("/api/videos/{video_id}/frame")
    def video_frame(video_id: str, t: float = 0.0) -> Response:
        if not math.isfinite(t) or t < 0:
            raise HTTPException(400, "The time must be zero or more seconds.")
        video = library.get(video_id)
        try:
            jpeg, actual = engine.read_frame(Path(video.path), t)
        except (OSError, ValueError) as error:
            raise HTTPException(400, f"That frame could not be read: {error}") from error
        headers = {"X-Frame-Time": f"{actual:.6f}", "Cache-Control": "no-store"}
        return Response(jpeg, media_type="image/jpeg", headers=headers)

    @app.get("/api/court/points")
    def court_points() -> list[CourtPointDef]:
        return engine.court_points()

    @app.get("/api/videos/{video_id}/calibration")
    def get_calibration(video_id: str) -> SavedCalibration | None:
        library.get(video_id)
        saved = store.calibration(video_id)
        return SavedCalibration.model_validate(saved) if saved else None

    @app.post("/api/videos/{video_id}/calibration")
    def post_calibration(video_id: str, body: CalibrationRequest) -> SavedCalibration:
        video = library.get(video_id)
        ids = [p.point_id for p in body.points]
        unknown = set(ids) - {p.id for p in engine.court_points()}
        if unknown:
            raise HTTPException(400, f"Unknown court points: {', '.join(sorted(unknown))}.")
        if len(ids) != len(set(ids)):
            raise HTTPException(400, "Each court point can only be placed once.")
        result = engine.calibrate(body.points, video.width, video.height)
        if body.confirmed and not result.ok:
            raise HTTPException(400, "These points cannot be confirmed: they do not fit a court.")
        saved = SavedCalibration(points=body.points, result=result, confirmed=body.confirmed)
        store.save_calibration(video_id, saved.model_dump())
        return saved

    @app.post("/api/videos/{video_id}/runs")
    def start_run(video_id: str, body: RunRequest) -> RunState:
        video = library.get(video_id)
        saved = store.calibration(video_id)
        if not saved or not saved["confirmed"]:
            raise HTTPException(409, "Mark the court and confirm the lines first.")
        if body.config.start_s >= video.duration_s:
            raise HTTPException(400, "The segment starts after the video ends.")
        click = body.identity
        if not (0 <= click.px <= video.width and 0 <= click.py <= video.height):
            raise HTTPException(400, "The click on yourself is outside the picture.")
        calibration = CalibrationResult.model_validate(saved["result"])
        return runs.start(video, calibration, body.config, click)

    @app.get("/api/runs")
    def list_runs() -> list[RunState]:
        return runs.states()

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str) -> RunState:
        return runs.state(run_id)

    @app.post("/api/runs/{run_id}/pause")
    def pause_run(run_id: str) -> RunState:
        return runs.pause(run_id)

    @app.post("/api/runs/{run_id}/resume")
    def resume_run(run_id: str) -> RunState:
        return runs.resume(run_id)

    @app.post("/api/runs/{run_id}/stop")
    def stop_run(run_id: str) -> RunState:
        return runs.stop(run_id)

    @app.post("/api/runs/{run_id}/identity")
    def run_identity(run_id: str, click: IdentityClick) -> RunState:
        return runs.set_identity(run_id, click)

    @app.get("/api/runs/{run_id}/calibration")
    def run_calibration(run_id: str) -> CalibrationResult:
        return runs.calibration(run_id)

    @app.post("/api/runs/{run_id}/correction")
    def correct(run_id: str, body: CorrectionRequest) -> RunResult:
        return runs.correct(run_id, body.from_s, body.to_s)

    @app.get("/api/runs/{run_id}/pause-origin")
    def pause_origin(run_id: str) -> PauseOrigin:
        return PauseOrigin(by_user=runs.paused_by_user(run_id))

    @app.get("/api/runs/{run_id}/heatmap")
    def run_heatmap(run_id: str) -> list[list[int]]:
        return runs.heatmap(run_id)

    @app.get("/api/runs/{run_id}/result")
    def run_result(run_id: str) -> RunResult:
        return runs.result(run_id)

    @app.websocket("/api/runs/{run_id}/live")
    async def live(socket: WebSocket, run_id: str) -> None:
        try:
            subscriber = runs.subscribe(run_id, asyncio.get_running_loop())
        except HTTPException:
            await socket.close(code=4404)
            return

        async def forward() -> None:
            while True:
                await subscriber.wake.wait()
                subscriber.wake.clear()
                states, frame = subscriber.take()
                for state in states:
                    await socket.send_text(state.model_dump_json())
                if frame:
                    # While this send waits on a slow client, newer frames replace each other.
                    await socket.send_bytes(encode_frame(*frame))

        async def until_closed() -> None:
            while (await socket.receive())["type"] != "websocket.disconnect":
                pass

        try:
            await socket.accept()
            tasks = [asyncio.create_task(forward()), asyncio.create_task(until_closed())]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
            # Not ``gather``: it can swap an outer cancellation for a child's own.
            await asyncio.wait(tasks)
            for task in done:
                with contextlib.suppress(WebSocketDisconnect):
                    task.result()
        finally:
            runs.unsubscribe(run_id, subscriber)

    if web_dist and (web_dist / "index.html").is_file():
        app.mount("/", Page(directory=web_dist, html=True))
    else:

        @app.get("/")
        def not_built() -> PlainTextResponse:
            return PlainTextResponse(BUILD_HINT, 503)

    return app
