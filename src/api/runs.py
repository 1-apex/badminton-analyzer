"""Run lifecycle: one active run, persisted records, and the live feed."""

import asyncio
import logging
import math
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from api.hub import Subscriber
from api.store import Store
from api.videos import fingerprint
from schemas.live import (
    CalibrationResult,
    IdentityClick,
    LiveFrame,
    LiveStats,
    RunConfig,
    RunResult,
    RunState,
    VideoInfo,
)

log = logging.getLogger(__name__)

ACTIVE = {"loading_models", "running", "paused"}
CELL_M = 0.5
HEAT_ROWS = math.ceil(13.40 / CELL_M)
HEAT_COLS = math.ceil(6.10 / CELL_M)
SAVE_EVERY_S = 2.0
REPLACED = (
    "The video file has changed since this run started, so it cannot be continued. "
    "Put the original file back, or start a new run."
)
INTERRUPTED = "Interrupted when the app closed. Continue to pick up where it left off."


def _empty_stats() -> LiveStats:
    return LiveStats(
        processed_frames=0, total_frames=0, process_fps=0, eta_s=None, me_tracked_pct=0,
        me_distance_m=0, me_speed_mps=None, decode_ms=0, detect_ms=0, pose_ms=0,
    )  # fmt: skip


def _count(grid: list[list[int]], x: float, y: float) -> None:
    """As in the saved result, the margin outside the lines counts in the nearest edge cell."""
    row = min(max(math.floor(y / CELL_M), 0), HEAT_ROWS - 1)
    col = min(max(math.floor(x / CELL_M), 0), HEAT_COLS - 1)
    grid[row][col] += 1


class Run:
    """A run's stored record plus, while this server drives it, the engine object."""

    def __init__(self, record: dict) -> None:
        self.record = record
        self.state = RunState.model_validate(record["state"])
        self.engine_run: Any = None
        self.latest: tuple[LiveFrame, bytes] | None = None
        self.heat: list[list[int]] | None = None
        self.needs_identity = False
        # Set by a correction: rows before this time are about to be withdrawn.
        self.recount_after: float | None = None
        # Tells the owner's own pause apart from one the engine made to ask for a click.
        self.paused_by_user = False
        self.subscribers: set[Subscriber] = set()
        self.saved_at = 0.0

    @property
    def active(self) -> bool:
        return self.engine_run is not None and self.state.status in ACTIVE


class RunManager:
    def __init__(self, engine: Any, store: Store) -> None:
        self.engine = engine
        self.store = store
        # _control serialises user actions. _data guards what engine callbacks touch.
        # Callbacks must never take _control: stop() may wait for the engine thread.
        self._control = threading.Lock()
        self._data = threading.RLock()
        self._runs: dict[str, Run] = {}
        for record in sorted(store.run_records(), key=lambda r: r["created"]):
            run = Run(record)
            if run.state.status in ACTIVE:
                self._close_interrupted(run)
            self._runs[record["id"]] = run

    def _close_interrupted(self, run: Run) -> None:
        """The server died during this run: report what is on disk, not what was last seen."""
        update: dict = {"status": "stopped", "message": INTERRUPTED}
        out_dir = self.store.run_dir(run.record["id"])
        try:
            update["stats"] = self.engine.saved_stats(out_dir, run.state.stats)
        except FileNotFoundError:  # killed before anything was saved
            update["stats"] = _empty_stats().model_copy(
                update={"total_frames": run.state.stats.total_frames}
            )
        except Exception as error:
            # One damaged run must not stop the app from opening; its row says what is wrong.
            log.exception("Could not read the saved rows of run %s", run.record["id"])
            update.update(
                status="failed",
                message=None,
                error=f"The saved results of this run could not be read: {error}",
            )
        run.state = run.state.model_copy(update=update)
        self._save(run)

    # ---- reading

    def _find(self, run_id: str) -> Run:
        run = self._runs.get(run_id)
        if run is None:
            raise HTTPException(404, "There is no run with that id.")
        return run

    def states(self) -> list[RunState]:
        with self._data:
            return [run.state for run in reversed(self._runs.values())]

    def state(self, run_id: str) -> RunState:
        with self._data:
            return self._find(run_id).state

    def active_run(self) -> Run | None:
        with self._data:
            return next((run for run in self._runs.values() if run.active), None)

    def calibration(self, run_id: str) -> CalibrationResult:
        """The one the saved positions were made with, even if the video was re-marked since."""
        with self._data:
            return CalibrationResult.model_validate(self._find(run_id).record["calibration"])

    def paused_by_user(self, run_id: str) -> bool:
        with self._data:
            return self._find(run_id).paused_by_user

    def result(self, run_id: str) -> RunResult:
        run = self._find(run_id)
        if run.active:
            raise HTTPException(409, "The result is ready once the run is stopped or finished.")
        try:
            return self.engine.load_result(self.store.run_dir(run_id))
        except FileNotFoundError as error:
            raise HTTPException(404, "This run has no saved result yet.") from error

    def heatmap(self, run_id: str) -> list[list[int]]:
        """Counts of the owner's on-floor positions.

        While a run is active they come from the frames as they arrive. Otherwise they are
        read from the saved rows, so that they always equal the saved result.
        """
        with self._data:
            run = self._find(run_id)
            if run.active and run.heat is not None:
                return [row[:] for row in run.heat]
        return self._stored_heat(run_id)

    def _stored_heat(self, run_id: str, until: float = math.inf) -> list[list[int]]:
        grid = [[0] * HEAT_COLS for _ in range(HEAT_ROWS)]
        try:
            saved = self.engine.load_result(self.store.run_dir(run_id))
        except FileNotFoundError:
            return grid
        for point in saved.points:
            if not point.airborne and point.t <= until:
                _count(grid, point.x, point.y)
        return grid

    # ---- control

    def _refuse_second_run(self) -> None:
        busy = self.active_run()
        if busy is not None:
            raise HTTPException(
                409, "Another run is in progress. Stop it before starting a new one."
            )

    def start(
        self,
        video: VideoInfo,
        calibration: CalibrationResult,
        config: RunConfig,
        identity: IdentityClick,
    ) -> RunState:
        with self._control:
            self._refuse_second_run()
            run_id = uuid.uuid4().hex[:12]
            state = RunState(
                id=run_id, video_id=video.id, status="loading_models", config=config,
                message="Starting", error=None, stats=_empty_stats(), backend_used=None,
            )  # fmt: skip
            try:
                content = fingerprint(Path(video.path))
            except OSError as error:
                raise HTTPException(409, "The video file could not be read.") from error
            run = Run({
                "id": run_id,
                "fingerprint": content,
                "created": time.time(),
                "video": video.model_dump(),
                "calibration": calibration.model_dump(),
                "identity": [identity.model_dump()],
                "state": state.model_dump(),
            })  # fmt: skip
            self._launch(run)
            return run.state

    def _launch(self, run: Run) -> None:
        run_id = run.record["id"]
        previous = run.state
        with self._data:
            self._runs[run_id] = run
            run.heat = self._stored_heat(run_id)
            run.latest = None
            run.needs_identity = False
            run.recount_after = None
            run.paused_by_user = False
        self._publish_state(
            run,
            previous.model_copy(
                update={"status": "loading_models", "message": "Starting", "error": None}
            ),
        )
        try:
            out_dir = self.store.run_dir(run_id)
            out_dir.mkdir(parents=True, exist_ok=True)
            engine_run = self.engine.LiveRun(
                run_id,
                VideoInfo.model_validate(run.record["video"]),
                CalibrationResult.model_validate(run.record["calibration"]),
                previous.config,
                # Every click so far: the engine needs the history to restore sides.
                [IdentityClick.model_validate(c) for c in run.record["identity"]],
                out_dir,
                lambda frame, jpeg: self._on_frame(run, frame, jpeg),
                lambda state: self._publish_state(run, state),
            )
            with self._data:
                run.engine_run = engine_run
            engine_run.start()
        except Exception as error:
            log.exception("Run %s could not start", run_id)
            with self._data:
                run.engine_run = None
            self._publish_state(
                run,
                run.state.model_copy(
                    update={"status": "failed", "message": None, "error": str(error)}
                ),
            )
            raise HTTPException(500, f"Processing could not start: {error}") from error

    def pause(self, run_id: str) -> RunState:
        with self._control:
            run = self._find(run_id)
            if not run.active:
                raise HTTPException(409, "This run is not running.")
            # A pause already in force was not made by this request.
            if run.engine_run.state.status != "paused":
                run.paused_by_user = True
            run.engine_run.pause()
            return run.engine_run.state

    def resume(self, run_id: str) -> RunState:
        """Resume a paused run, or continue one that was stopped, failed or interrupted."""
        with self._control:
            run = self._find(run_id)
            if run.active:
                run.paused_by_user = False
                run.engine_run.resume()
                return run.engine_run.state
            if run.state.status == "done":
                raise HTTPException(409, "This run has already finished.")
            self._refuse_second_run()
            if not Path(run.record["video"]["path"]).is_file():
                raise HTTPException(409, "The video file for this run has moved or been deleted.")
            self._refuse_replaced_video(run.record)
            self._launch(run)
            return run.state

    def _refuse_replaced_video(self, record: dict) -> None:
        """Continuing on another file under the same name would mix two videos."""
        video = VideoInfo.model_validate(record["video"])
        path = Path(video.path)
        stored = record.get("fingerprint")
        try:
            if stored:
                # The time alone is not proof of a change: copying a file back resets it.
                current = fingerprint(path)
                same = all(current[key] == stored[key] for key in ("size", "sha256"))
            else:  # a run saved before fingerprints: compare what was recorded
                now = self.engine.probe(path)
                same = (now.width, now.height) == (video.width, video.height) and math.isclose(
                    now.duration_s, video.duration_s, abs_tol=0.05
                )
        except Exception as error:
            log.warning("Could not check the video of run %s", record["id"], exc_info=True)
            raise HTTPException(409, f"The video file could not be checked: {error}") from error
        if not same:
            raise HTTPException(409, REPLACED)

    def stop(self, run_id: str) -> RunState:
        with self._control:
            run = self._find(run_id)
            if not run.active:
                return run.state
            run.engine_run.stop()
            return run.engine_run.state

    def set_identity(self, run_id: str, click: IdentityClick) -> RunState:
        with self._control:
            run = self._find(run_id)
            if not run.active:
                raise HTTPException(409, "Continue the run before clicking yourself again.")
            run.engine_run.set_identity(click)
            with self._data:
                if click.wrong_from is not None:
                    run.recount_after = click.t
                run.record["identity"].append(click.model_dump())
                self._save(run)
            return run.engine_run.state

    def correct(self, run_id: str, from_s: float, to_s: float | None) -> RunResult:
        """The owner says a stretch of a stopped or finished run was not them."""
        with self._control:
            run = self._find(run_id)
            if run.active:
                raise HTTPException(409, "While a run is in progress, click yourself instead.")
            try:
                # The engine saves the correction with the run, so a continued run knows it.
                result = self.engine.apply_correction(self.store.run_dir(run_id), from_s, to_s)
            except FileNotFoundError as error:
                raise HTTPException(404, "This run has no saved result yet.") from error
            except ValueError as error:
                raise HTTPException(400, str(error)) from error
            with self._data:
                stats = run.state.stats.model_copy(
                    update={
                        "me_distance_m": result.distance_m,
                        "me_tracked_pct": result.tracked_pct,
                    }
                )
                run.state = run.state.model_copy(update={"stats": stats})
                run.latest = None
                self._save(run)
            return result

    def shutdown(self, timeout_s: float = 20.0) -> None:
        """Ask the engine to stop and save before the server exits."""
        run = self.active_run()
        if run is None:
            return
        run.engine_run.stop()
        deadline = time.monotonic() + timeout_s
        while run.active and time.monotonic() < deadline:
            time.sleep(0.05)
        if run.active:
            log.warning("Run %s did not stop within %.0f s", run.record["id"], timeout_s)

    # ---- engine callbacks (engine thread)

    def _save(self, run: Run) -> None:
        run.record["state"] = run.state.model_dump()
        self.store.save_run(run.record)
        run.saved_at = time.monotonic()

    def _publish_state(self, run: Run, state: RunState) -> None:
        with self._data:
            changed = (
                state.status != run.state.status
                or state.clothing_too_alike != run.state.clothing_too_alike
            )
            run.state = state
            for subscriber in run.subscribers:
                subscriber.put_state(state)
            if changed or time.monotonic() - run.saved_at > SAVE_EVERY_S:
                try:
                    self._save(run)
                except OSError:
                    # Losing one snapshot must not kill processing; the next one retries.
                    log.exception("Could not save the record of run %s", run.record["id"])

    def _on_frame(self, run: Run, frame: LiveFrame, jpeg: bytes) -> None:
        # When the engine starts doubting who it follows, or the owner says it was wrong, it
        # withdraws samples already saved. Counts taken from frames are then wrong: recount.
        recounted = None
        corrected = run.recount_after is not None and frame.t > run.recount_after
        if corrected or (frame.needs_identity and not run.needs_identity):
            try:
                recounted = self._stored_heat(run.record["id"], until=frame.t)
            except OSError:
                log.exception("Could not recount the heatmap of run %s", run.record["id"])
        with self._data:
            if recounted is not None:
                run.heat = recounted
            run.needs_identity = frame.needs_identity
            if corrected:
                run.recount_after = None
            run.latest = (frame, jpeg)
            run.state = run.state.model_copy(update={"stats": frame.stats})
            if run.heat is not None and recounted is None:
                for person in frame.people:
                    if person.role == "me" and not person.airborne and person.court_xy:
                        _count(run.heat, *person.court_xy)
            for subscriber in run.subscribers:
                subscriber.put_frame(frame, jpeg)

    # ---- live clients

    def subscribe(self, run_id: str, loop: asyncio.AbstractEventLoop) -> Subscriber:
        """A new client immediately gets the current state and the newest frame."""
        with self._data:
            run = self._find(run_id)
            subscriber = Subscriber(loop)
            subscriber.put_state(run.state)
            if run.latest:
                subscriber.put_frame(*run.latest)
            run.subscribers.add(subscriber)
            return subscriber

    def unsubscribe(self, run_id: str, subscriber: Subscriber) -> None:
        with self._data:
            self._find(run_id).subscribers.discard(subscriber)
