"""Live extraction engine: video to player tracks in court metres.

The public names of the Phase 0A contract are importable from here. A :class:`LiveRun` works
on its own thread; callbacks run on two further threads so a slow or failing consumer cannot
stall or crash processing. ``on_frame`` gets the newest frame only: frames are dropped, never
queued. State changes are all delivered, in order.

``backend_factory`` is the seam for other inference hardware (see :mod:`extract.pose`).
"""

import json
import logging
import math
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np

from extract import store
from extract.appearance import (
    CORRECTED_REASON,
    LOST_S,
    MISSED_REASON,
    SIMILAR_MESSAGE,
    IdentityCheck,
    reference_colour,
    signature,
)
from extract.geometry import NET_Y, calibrate, court_points
from extract.looks import Gallery, Look, Profile, look_of, same_look
from extract.motion import Odometer
from extract.pose import N_KEYPOINTS, BackendFactory, PoseBackend, create_backend
from extract.store import load_result
from extract.tracking import (
    CONTEST_M,
    MAX_POSED,
    AirborneDetector,
    Candidate,
    SideTracker,
    crop_region,
    foot_point,
    lowest_foot_v,
    match_click,
    on_court,
    side_of,
    worth_posing,
)
from extract.video import encode_jpeg, frame_at, iter_frames, probe, read_frame, to_bgr
from schemas.live import (
    CalibrationResult,
    IdentityClick,
    LiveFrame,
    LiveStats,
    Person,
    RunConfig,
    RunResult,
    RunState,
    VideoInfo,
)

__all__ = ["LiveRun", "calibrate", "court_points", "load_result", "probe", "read_frame"]

log = logging.getLogger(__name__)

PART_SECONDS = 10.0
STREAM_WIDTH = 1280
STATE_EVERY_S = 1.0
_EPS = 1e-4
_CLICK_SOON_S = 2.0  # a waiting click this close ahead answers the end-change prompt
_NOT_IDENTIFIED = "not identified yet: click yourself on a frame"
_NOT_YOU = "you said this was not you"
_UNCONFIRMED = "could not confirm it was you"


class _Dispatcher:
    """Runs a callback on its own thread. With ``newest_only``, stale items are dropped."""

    def __init__(self, deliver: Callable, newest_only: bool) -> None:
        self._deliver = deliver
        self._items: deque = deque(maxlen=1 if newest_only else None)
        self._condition = threading.Condition()
        self._busy = False
        self._closed = False
        self.thread = threading.Thread(target=self._loop, daemon=True, name="live-callback")
        self.thread.start()

    def put(self, item: tuple) -> None:
        with self._condition:
            self._items.append(item)
            self._condition.notify_all()

    def drain(self, timeout: float) -> None:
        with self._condition:
            self._condition.wait_for(lambda: not self._items and not self._busy, timeout)

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._condition.notify_all()

    def _loop(self) -> None:
        while True:
            with self._condition:
                self._condition.wait_for(lambda: self._items or self._closed)
                if not self._items:
                    return
                item = self._items.popleft()
                self._busy = True
            try:
                self._deliver(*item)
            except Exception:
                log.exception("live callback failed; processing continues")
            with self._condition:
                self._busy = False
                self._condition.notify_all()


def apply_correction(
    out_dir: str | Path,
    wrong_from: float | IdentityClick,
    wrong_to: float | None = None,
) -> RunResult:
    """Apply "that was not me" to a saved run that no :class:`LiveRun` is driving.

    Labels from ``wrong_from`` to ``wrong_to`` (both included, in video seconds) become a gap;
    None means to the end of what was processed. Later rows are kept. Corrections can be
    repeated and may overlap. If one reaches the end of the processed part, continuing the run
    asks for a click before anything more is labelled. An :class:`IdentityClick` with
    ``wrong_from`` is also accepted in place of the two times. Raises ValueError for a missing
    or backwards range, FileNotFoundError if nothing is saved in ``out_dir``.
    """
    if isinstance(wrong_from, IdentityClick):
        wrong_from = wrong_from.wrong_from
    if wrong_from is None or wrong_from < 0:
        raise ValueError("A correction needs the time it starts at.")
    if wrong_to is not None and wrong_to < wrong_from:
        raise ValueError("A correction cannot end before it starts.")
    out_dir = Path(out_dir)
    state = store.read_state(out_dir)
    if state is None:
        raise FileNotFoundError(f"No run saved in {out_dir}")
    rows = [r for r in store.read_rows(out_dir) if r["role"] == "me"]
    end = math.inf if wrong_to is None else wrong_to
    inside = [r["k"] for r in rows if wrong_from - _EPS <= r["t"] <= end + _EPS]
    if inside:
        store.void_rows(out_dir, inside[0], _NOT_YOU, to_k=inside[-1])
        # nothing learned while the wrong person may have been followed is kept
        state.pop("looks", None)
        state["tentative"] = {}
        check = IdentityCheck.from_dict(state.get("identity_check") or {})
        check.theirs, check.too_similar, check.doubt_from, check.doubts = None, False, None, 0
        if inside[-1] == rows[-1]["k"]:
            check.ask(CORRECTED_REASON)
            check.must_click = True
        state["identity_check"] = check.to_dict()
        state["disowned"] = [*state.get("disowned", []), [wrong_from, wrong_to]]
        store.write_state(out_dir, state)
    return load_result(out_dir)


def saved_stats(out_dir: str | Path, stats: LiveStats) -> LiveStats:
    """``stats`` with its progress figures replaced by what is really on disk.

    For a run that was killed: figures recorded elsewhere may differ from the saved rows.
    """
    result = load_result(out_dir)
    processed = sum(r["role"] == "me" for r in store.read_rows(Path(out_dir)))
    return stats.model_copy(
        update={
            "processed_frames": processed,
            "total_frames": max(stats.total_frames, processed),
            "me_tracked_pct": result.tracked_pct,
            "me_distance_m": result.distance_m,
        }
    )


def _key(click: IdentityClick) -> tuple:
    plain = (click.t, click.px, click.py)
    return plain if click.wrong_from is None else (*plain, click.wrong_from)


def _overlap(a: tuple, b: tuple) -> float:
    """Intersection over union of two boxes."""
    width = max(min(a[2], b[2]) - max(a[0], b[0]), 0)
    height = max(min(a[3], b[3]) - max(a[1], b[1]), 0)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - width * height
    return width * height / union if union > 0 else 0.0


def _crowded(people: list[Person], side: str, xy: tuple, skip: int | None) -> bool:
    """Whether anyone but ``people[skip]`` could be mistaken for a player standing at ``xy``.

    Someone over the net cannot; someone overlapping at a similar size in the picture can.
    """
    me = None if skip is None else people[skip].box
    for i, p in enumerate(people):
        if i == skip or (me and _overlap(p.box, me) > 0.6):  # the same person detected twice
            continue
        if p.court_xy:
            same = side_of(p.court_xy[1]) == side or abs(p.court_xy[1] - NET_Y) <= 0.5
            if not same:
                continue
            if math.dist(p.court_xy, xy) < CONTEST_M:
                return True
        if me and _overlap(p.box, me) > 0.3:
            ratio = (p.box[3] - p.box[1]) / max(me[3] - me[1], 1)
            if 0.75 <= ratio <= 1.33:
                return True
    return False


class _Stopped(Exception):
    pass


class LiveRun:
    def __init__(
        self,
        run_id: str,
        video: VideoInfo,
        calibration: CalibrationResult,
        config: RunConfig,
        identity: IdentityClick | Sequence[IdentityClick] | None,
        out_dir: str | Path,
        on_frame: Callable[[LiveFrame, bytes], None],
        on_state: Callable[[RunState], None],
        *,
        backend_factory: BackendFactory | None = None,
    ) -> None:
        if not calibration.ok or calibration.homography is None:
            raise ValueError("The court is not calibrated.")
        self._end = video.duration_s if config.end_s is None else config.end_s
        if config.start_s >= self._end:
            raise ValueError("The chosen start is at or after the end of the video.")
        self.run_id = run_id
        self.video = video
        self.config = config
        self.out_dir = Path(out_dir)
        self._p2c = np.array(calibration.homography, dtype=float)
        self._crop = crop_region(self._p2c, video.width, video.height)
        self._factory = backend_factory or create_backend
        if identity is None:
            identity = []
        elif isinstance(identity, IdentityClick):
            identity = [identity]
        self._clicks: list[IdentityClick] = list(identity)

        self._lock = threading.RLock()
        self._pause = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._on_frame, self._on_state = on_frame, on_state
        self._frames: _Dispatcher | None = None
        self._states: _Dispatcher | None = None
        total = math.ceil((self._end - config.start_s) * config.sample_fps - _EPS)
        self._state = RunState(
            id=run_id,
            video_id=video.id,
            status="loading_models",
            config=config,
            message="Starting",
            error=None,
            stats=LiveStats(
                processed_frames=0,
                total_frames=max(total, 0),
                process_fps=0,
                eta_s=None,
                me_tracked_pct=0,
                me_distance_m=0,
                me_speed_mps=None,
                decode_ms=0,
                detect_ms=0,
                pose_ms=0,
            ),
            backend_used=None,
        )

        # track state, rebuilt from the saved rows on resume
        self._rows: list[dict] = []
        self._next_k = 0
        self._processed = 0
        self._tracked = 0
        self._last_t: float | None = None
        self._odometer = Odometer()
        self._side: str | None = None
        self._disowned: list = []  # corrections made to the saved run
        self._tentative: dict[str, int] = {}  # role -> first sample not yet confirmed
        self._ended_early: float | None = None
        self._trackers = {"me": SideTracker("your"), "opponent": SideTracker("the opponent's")}
        self._airborne = {"me": AirborneDetector(), "opponent": AirborneDetector()}
        self._applied: set[tuple] = set()
        self._retracted: set[tuple] = set()
        self._resume_clicks: list[IdentityClick] = []
        self._ask_now = False  # pause after the current sample for a click
        self._saved_check: dict | None = None
        self._owns_out_dir = False
        self._parked = False  # the run thread is waiting in a pause
        self._written = ""
        self._check = IdentityCheck()
        self._profiles = {"me": Profile(), "opponent": Profile()}
        self._gallery = Gallery()
        self._show_saved_stats()

    def _show_saved_stats(self) -> None:
        """A continued run reports its saved counts from the start, not zeros."""
        saved = store.read_state(self.out_dir) if self.out_dir.is_dir() else None
        if saved is None or saved["video_id"] != self.video.id:
            return
        if saved.get("identity_check"):
            self._check = IdentityCheck.from_dict(saved["identity_check"])
            self._state.clothing_too_alike = self._check.alike
        self._recount()
        if self._processed:
            stats = self._state.stats
            stats.processed_frames = self._processed
            stats.total_frames = max(stats.total_frames, self._processed)
            stats.me_tracked_pct = 100.0 * self._tracked / self._processed
            stats.me_distance_m = self._odometer.distance_m

    def _recount(self) -> list[dict]:
        """Rebuild counters and distance from the rows on disk; returns the owner's rows."""
        mine = [r for r in store.read_rows(self.out_dir) if r["role"] == "me"]
        self._odometer = Odometer()
        self._tracked = 0
        for row in mine:
            tracked = row["x"] is not None
            self._odometer.add(
                row["t"], (row["x"], row["y"]) if tracked and not row["airborne"] else None
            )
            self._tracked += tracked
        self._processed = len(mine)
        self._last_t = mine[-1]["t"] if mine else None
        return mine

    def _withdraw(
        self, from_k: int, reason: str, roles: tuple[str, ...] = ("me", "opponent")
    ) -> None:
        """Turn what was labelled since ``from_k`` into a gap, saved parts included."""
        self._flush()
        store.void_rows(self.out_dir, from_k, reason, roles)
        self._recount()

    def _retract(self, wrong_from: float) -> None:
        """The owner says the labels since ``wrong_from`` were wrong."""
        self._flush()
        first = next(
            (r["k"] for r in store.read_rows(self.out_dir) if r["t"] >= wrong_from - _EPS), None
        )
        if first is not None:
            self._withdraw(first, _NOT_YOU)
        # whatever was learned about the opponent came from the wrong pick
        self._check.theirs, self._check.too_similar = None, False
        self._check.doubt_from, self._check.doubts = None, 0
        self._profiles["opponent"], self._gallery = Profile(), Gallery()
        self._tentative.clear()
        self._save_state()

    def _apply_corrections(self) -> None:
        """Withdraw what waiting corrections disown, without waiting for processing."""
        with self._lock:
            due = [
                c
                for c in self._clicks
                if c.wrong_from is not None
                and _key(c) not in self._applied
                and _key(c) not in self._retracted
            ]
            for click in due:
                self._retracted.add(_key(click))
                self._retract(click.wrong_from)
            if due:
                self._refresh_stats()

    def _withdraw_tentative(self, role: str) -> None:
        start = self._tentative.pop(role, None)
        if start is not None:
            self._withdraw(start, _UNCONFIRMED, (role,))

    def _refresh_stats(self) -> None:
        stats = self._state.stats
        stats.me_tracked_pct = 100.0 * self._tracked / max(self._processed, 1)
        stats.me_distance_m = self._odometer.distance_m

    # control

    @property
    def state(self) -> RunState:
        with self._lock:
            return self._state.model_copy(deep=True)

    def start(self) -> None:
        with self._lock:
            if self._thread is not None:
                raise RuntimeError("This run was already started.")
            self._frames = _Dispatcher(self._deliver_frame, newest_only=True)
            self._states = _Dispatcher(self._on_state, newest_only=False)
            self._thread = threading.Thread(target=self._run, daemon=True, name="live-run")
            self._thread.start()

    def pause(self) -> None:
        with self._lock:
            self._pause.set()
            if self._state.status == "running":
                self._set(status="paused")

    def resume(self) -> None:
        with self._lock:
            self._pause.clear()
            if self._state.status == "paused":
                self._set(status="running")

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            if self._thread is None:
                self._state.status = "stopped"

    def set_identity(self, click: IdentityClick) -> None:
        """Applies to samples from ``click.t`` on. Samples already processed are not redone."""
        with self._lock:
            self._clicks.append(click)
            # while the run thread is busy it picks the click up itself
            if self._owns_out_dir and (self._parked or not self._thread.is_alive()):
                self._apply_corrections()
                self._save_state()

    def join(self, timeout: float | None = None) -> bool:
        """Wait for the run to end and its callbacks to finish. False on timeout."""
        deadline = None if timeout is None else time.monotonic() + timeout
        for thread in (
            self._thread,
            self._frames and self._frames.thread,
            self._states and self._states.thread,
        ):
            if thread is None:
                continue
            thread.join(None if deadline is None else max(0.0, deadline - time.monotonic()))
            if thread.is_alive():
                return False
        return True

    # internals

    def _deliver_frame(self, frame: LiveFrame, image: np.ndarray) -> None:
        self._on_frame(frame, encode_jpeg(image, STREAM_WIDTH))

    def _set(self, **changes) -> None:
        with self._lock:
            for key, value in changes.items():
                setattr(self._state, key, value)
            self._state.clothing_too_alike = self._check.alike
            if self._states:
                self._states.put((self._state.model_copy(deep=True),))

    def _save_state(self) -> None:
        with self._lock:
            self._write_state(
                {
                    "run_id": self.run_id,
                    "video_id": self.video.id,
                    "video_path": self.video.path,
                    "status": self._state.status,
                    "config": self.config.model_dump(),
                    "identity": [c.model_dump() for c in self._clicks],
                    "identity_check": self._check.to_dict(),
                    "looks": {
                        **{role: p.to_dict() for role, p in self._profiles.items()},
                        "others": self._gallery.to_list(),
                    },
                    "applied": [list(a) for a in self._applied],
                    "tentative": self._tentative,
                    "disowned": self._disowned,
                    "ended_early_at_s": self._state.ended_early_at_s,
                }
            )

    def _write_state(self, state: dict) -> None:
        text = json.dumps(state)
        if text != self._written:  # an unchanged file is not rewritten
            store.write_state(self.out_dir, state)
            self._written = text

    def _write_rows(self) -> None:
        """Put the open part on disk, so that progress is never reported before it is saved."""
        store.write_part(self.out_dir, self._rows)

    def _flush(self) -> None:
        store.write_part(self.out_dir, self._rows)
        self._rows = []
        self._save_state()

    def _checkpoint(self) -> None:
        """Honour stop and pause. Corrections are applied while waiting, not on resume."""
        if self._stop.is_set():
            raise _Stopped
        if not self._pause.is_set():
            return
        if self._state.status != "paused":
            self._set(status="paused")
        self._flush()
        with self._lock:
            self._parked = True
            self._apply_corrections()
        try:
            while self._pause.is_set():
                if self._stop.wait(0.02):
                    raise _Stopped
        finally:
            with self._lock:  # a correction being applied finishes before processing goes on
                self._parked = False
        if self._state.status == "paused":
            self._set(status="running")

    def _restore(self) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        saved = store.read_state(self.out_dir)
        if saved is None:
            return
        if saved["video_id"] != self.video.id:
            raise ValueError("This folder holds a run of a different video.")
        for key in ("start_s", "sample_fps", "model"):
            if saved["config"][key] != getattr(self.config, key):
                raise ValueError(
                    f"Cannot resume: {key} was {saved['config'][key]}, "
                    f"now {getattr(self.config, key)}."
                )
        with self._lock:
            old = [IdentityClick(**c) for c in saved["identity"]]
            self._clicks = old + [c for c in self._clicks if c not in old]
            # a correction with no position pointed at is not a click on anybody
            self._clicks = [
                c for c in self._clicks if c.wrong_from is None or (c.px, c.py) != (0, 0)
            ]
        self._tentative = dict(saved.get("tentative", {}))
        self._disowned = saved.get("disowned", [])
        self._load_identity(saved)
        applied = {tuple(a) for a in saved.get("applied", [])}
        self._applied.update(applied)  # kept even if this run is killed before it replays them
        for click in self._clicks:
            if click.wrong_from is not None and _key(click) not in applied:
                self._retracted.add(_key(click))
                self._retract(click.wrong_from)
        if saved.get("identity_check"):
            self._saved_check = self._check.to_dict()
        rows = store.read_rows(self.out_dir)
        for row in rows:
            if row["x"] is not None:
                # whoever was near at the time is unknown now: ask the clothing
                self._trackers[row["role"]].seed(row["t"], (row["x"], row["y"]), contested=True)
        mine = self._recount()
        if mine:
            self._next_k = self._k_after(mine[-1]["t"])
            # Clicks already in force: restore the side without resetting the trackers.
            # A click made while paused or stopped is not among them and still applies.
            if "applied" in saved:
                done = [c for c in old if _key(c) in applied]
            else:
                done = [c for c in old if c.t <= mine[-1]["t"] + _EPS]
            # a click made inside a disowned stretch is the last one to rely on
            trusted = [
                c
                for c in done
                if not any(
                    a - _EPS <= c.t <= (math.inf if b is None else b) + _EPS
                    for a, b in self._disowned
                )
            ]
            self._resume_clicks = sorted(trusted or done, key=lambda c: c.t)

    def _load_identity(self, saved: dict) -> None:
        if saved.get("identity_check"):
            self._check = IdentityCheck.from_dict(saved["identity_check"])
        looks = saved.get("looks")
        if looks:
            self._profiles = {"me": Profile(), "opponent": Profile()}
            for role, profile in self._profiles.items():
                profile.load(looks[role])
            self._gallery = Gallery()
            self._gallery.load(looks["others"])

    def _k_after(self, t: float) -> int:
        return math.floor((t - self.config.start_s) * self.config.sample_fps + _EPS) + 1

    def _target(self, k: int) -> float:
        return self.config.start_s + k / self.config.sample_fps

    def _load_backend(self, sample: np.ndarray) -> PoseBackend:
        """Load on a helper thread so that stop works during a long download."""
        result: dict = {}

        def load() -> None:
            try:
                result["backend"] = self._factory(
                    self.config.model,
                    self.config.backend,
                    sample,
                    lambda message: self._set(message=message),
                )
            except BaseException as error:  # handed back to the run thread, not lost
                result["error"] = error

        loader = threading.Thread(target=load, daemon=True, name="model-load")
        loader.start()
        while loader.is_alive():
            if self._stop.is_set():
                raise _Stopped
            loader.join(0.05)
        if "error" in result:
            raise result["error"]
        return result["backend"]

    def _cut(self, image: np.ndarray) -> np.ndarray:
        x1, y1, x2, y2 = self._crop
        return image[y1:y2, x1:x2]

    def _people(self, backend: PoseBackend, image: np.ndarray) -> tuple[list[Person], list, float]:
        """Detect and pose. Returns people, their lowest-foot heights and the detect time."""
        started = time.perf_counter()
        x1, y1 = self._crop[:2]
        cut = self._cut(image)
        boxes = backend.detect(cut)
        detect_ms = (time.perf_counter() - started) * 1000
        height, width = image.shape[:2]
        if len(boxes):
            boxes = np.clip(boxes + [x1, y1, x1, y1], 0, [width, height, width, height])
        ranked = []
        for i, box in enumerate(boxes):
            rank = worth_posing(box, self._p2c, height)
            if rank is not None:
                ranked.append((rank, i))
        chosen = [i for _, i in sorted(ranked)[:MAX_POSED]]
        self._checkpoint()
        keypoints, scores = backend.pose(cut, boxes[chosen] - [x1, y1, x1, y1])
        keypoints = keypoints + [x1, y1]
        people, foot_heights = [], []
        for i, box in enumerate(boxes):
            points = [(0.0, 0.0, 0.0)] * N_KEYPOINTS
            foot_px = court = low = None
            if i in chosen:
                j = chosen.index(i)
                points = [
                    (float(x), float(y), float(s))
                    for (x, y), s in zip(keypoints[j], scores[j], strict=True)
                ]
                foot_px, court = foot_point(keypoints[j], scores[j], self._p2c, width, height)
                low = lowest_foot_v(keypoints[j], scores[j])
            people.append(
                Person(
                    box=tuple(float(v) for v in box),
                    keypoints=points,
                    role="other",
                    foot_px=foot_px,
                    court_xy=court,
                    airborne=False,
                )
            )
            foot_heights.append(low)
        return people, foot_heights, detect_ms

    def _apply_click(
        self,
        backend: PoseBackend,
        click: IdentityClick,
        t: float,
        people: list[Person],
        image: np.ndarray | None,
    ) -> None:
        image_people = people
        if image is None or abs(click.t - t) > 0.5 / max(self.video.avg_fps, 1.0):
            # the clicked frame is not the one in hand: look at that frame itself
            image, _ = frame_at(self.video.path, click.t)
            image_people = self._people(backend, image)[0]
        boxes = [np.array(p.box) for p in image_people]
        found = match_click(click.px, click.py, boxes, [p.court_xy for p in image_people])
        for tracker in self._trackers.values():
            tracker.reset()
        self._tentative.clear()
        for detector in self._airborne.values():
            detector.reset()  # the role may now be a different person
        if found is None:
            self._side = None
            self._check.ask(MISSED_REASON)
            self._set(message=MISSED_REASON)
            self._ask_now = self.config.pause_on_end_change
            return
        xy = image_people[found].court_xy
        self._side = side_of(xy[1])
        self._trackers["me"].seed(click.t, xy)
        reference = reference_colour(self._cut(image))
        keypoints = image_people[found].keypoints
        self._check.click(signature(image, keypoints, reference))
        clicked = look_of(image, keypoints, reference)
        if clicked:
            self._profiles["me"].seed(clicked)
            self._gallery.forget(clicked)
        self._set(message=f"From {click.t:.1f} s you are on the {self._side} side.")

    def _identify(
        self, backend: PoseBackend, t: float, people: list[Person], image: np.ndarray
    ) -> None:
        with self._lock:
            due = sorted(
                (c for c in self._clicks if c.t <= t + 1e-3 and _key(c) not in self._applied),
                key=lambda c: c.t,
            )
        for click in due:
            if click.wrong_from is not None and _key(click) not in self._retracted:
                self._retract(click.wrong_from)
            self._apply_click(backend, click, t, people, image)
            self._applied.add(_key(click))
        if due:
            self._save_state()

    def _replay_clicks(self, backend: PoseBackend) -> None:
        """After a resume: recover the side from the last click already in force."""
        if not self._resume_clicks:
            return
        history = self._trackers
        learned = self._profiles, self._gallery
        self._profiles = {"me": Profile(), "opponent": Profile()}
        self._gallery = Gallery()
        self._trackers = {"me": SideTracker("your"), "opponent": SideTracker("the opponent's")}
        self._applied.update(_key(c) for c in self._resume_clicks)
        self._apply_click(backend, self._resume_clicks[-1], math.inf, [], None)
        self._trackers = history
        if learned[0]["me"].ref:
            self._profiles, self._gallery = learned
        if self._saved_check:  # what was learned since the click wins over the click alone
            self._check = IdentityCheck.from_dict(self._saved_check)
        self._ask_now = False  # the saved state decides whether to ask again
        if self._check.needs_identity:
            self._set(message=self._check.reason)

    def _judge(
        self, role: str, side: str, people: list[Person], looks: list[Look]
    ) -> list[Candidate]:
        """The people on one side of the net, each compared with everyone else known."""
        other = "opponent" if role == "me" else "me"
        # someone visibly over the net wearing a look cannot also be here in it
        across = [
            looks[i]
            for i, p in enumerate(people)
            if p.court_xy and side_of(p.court_xy[1]) != side and abs(p.court_xy[1] - NET_Y) > 0.5
        ]
        known = self._gallery.rivals(across) if role == "me" else []
        theirs = self._profiles[other].ref
        if theirs and not any(same_look(theirs, a) for a in across):
            known.append(theirs)
        here = [
            i
            for i, p in enumerate(people)
            if p.court_xy and on_court(p.court_xy) and side_of(p.court_xy[1]) == side
        ]
        candidates = []
        for i in here:
            beside = [
                looks[j]
                for j in here
                if j != i and looks[j] and _overlap(people[i].box, people[j].box) < 0.4
            ]
            verdict = self._profiles[role].judge(looks[i], known + beside)
            candidates.append(Candidate(i, people[i].court_xy, verdict))
        return candidates

    def _label_players(
        self, k: int, t: float, image: np.ndarray, people: list[Person]
    ) -> tuple[dict[str, int], str | None]:
        """Who is the owner and who the opponent in this sample, or why the owner is not."""
        reference = reference_colour(self._cut(image))
        looks = [look_of(image, p.keypoints, reference) for p in people]
        other_side = "far" if self._side == "near" else "near"
        chosen: dict[str, int] = {}
        looked_at: dict[str, np.ndarray | None] = {}
        choices, present, clear = {}, {}, {}
        for role, side in (("me", self._side), ("opponent", other_side)):
            candidates = self._judge(role, side, people, looks)
            tracker = self._trackers[role]

            def crowded(xy, skip, side=side, people=people):
                return _crowded(people, side, xy, skip)

            choice = tracker.select(t, candidates, crowded)
            choices[role], present[role] = choice, bool(candidates)
            picked = choice.candidate
            clear[role] = picked is not None and not crowded(picked.xy, picked.index)
            only = picked or (candidates[0] if len(candidates) == 1 else None)
            if picked:
                chosen[role] = picked.index
            if only:
                looked_at[role] = signature(image, people[only.index].keypoints, reference)

            # continuity labels are withdrawn if the clothing then contradicts them
            if choice.candidate is None:
                if any(c.verdict == "no" and tracker.near_last(c.xy, t) for c in candidates):
                    self._withdraw_tentative(role)
            elif choice.tentative:
                self._tentative.setdefault(role, k)
            else:
                self._tentative.pop(role, None)

        me = choices["me"]
        confirmed = me.candidate is not None and me.candidate.verdict == "yes" and clear["me"]
        event = self._check.observe(k, looked_at.get("me"), looked_at.get("opponent"), confirmed)
        if event == "flag":
            self._trackers["opponent"].reset()
            self._withdraw(self._check.doubt_from, self._check.reason)
            self._tentative.clear()
        elif event == "clear":
            self._set(message="You are back on your side; tracking continues.")
        elif event == "similar":
            self._set(message=SIMILAR_MESSAGE)

        if me.candidate and not me.tentative:
            if not self._check.needs_identity:
                self._check.found()
        elif me.candidate is None and present["me"]:
            limit = max(2, round(LOST_S * self.config.sample_fps))
            if self._check.missed(k, limit):
                event = "flag"
                self._withdraw(self._check.unmatched_from, self._check.reason)
                self._tentative.clear()
        if event == "flag":
            self._set(message=self._check.reason)
            self._ask_now = self.config.pause_on_end_change
        elif not self._check.needs_identity:
            self._learn(people, looks, chosen, clear, confirmed)
        if self._state.clothing_too_alike != self._check.alike:
            self._set()
        return chosen, me.reason

    def _learn(
        self,
        people: list[Person],
        looks: list[Look],
        chosen: dict[str, int],
        clear: dict[str, bool],
        confirmed: bool,
    ) -> None:
        """Update looks only from samples where nobody could have been mistaken for another."""
        if "me" not in chosen or not clear["me"]:
            return
        mine = chosen["me"]
        self._profiles["me"].learn(looks[mine])
        theirs = chosen.get("opponent")
        if theirs is not None and clear["opponent"] and (confirmed or theirs != mine):
            self._profiles["opponent"].learn(looks[theirs])
        others = []
        for i, p in enumerate(people):
            apart = p.court_xy is None or math.dist(p.court_xy, people[mine].court_xy) > 0.8
            if i != mine and apart and _overlap(p.box, people[mine].box) < 0.1:
                others.append(looks[i])
        self._gallery.see(others)

    def _click_waiting(self, t: float) -> bool:
        with self._lock:
            return any(
                _key(c) not in self._applied and c.t <= t + _CLICK_SOON_S for c in self._clicks
            )

    def _ask_for_click(self, t: float) -> None:
        """Pause until resumed. Resuming with no click means carry on without labels."""
        self._ask_now = False
        self._frames.drain(1.0)  # the frame that raised the question goes out first
        with self._lock:
            self._pause.set()
            self._state.status = "paused"
            self._flush()  # saved before the question is announced
            self._set(message=self._check.reason)
        self._checkpoint()
        if self._check.needs_identity and not self._click_waiting(t):
            self._check.declined = True
            self._set(message="Carrying on. Nothing is recorded until you click yourself.")
            self._save_state()

    def _sample(
        self, backend: PoseBackend, k: int, t: float, image: np.ndarray, decode_ms: float
    ) -> tuple[LiveFrame, LiveStats]:
        started = time.perf_counter()
        people, foot_heights, detect_ms = self._people(backend, image)
        pose_ms = (time.perf_counter() - started) * 1000 - detect_ms
        self._identify(backend, t, people, image)

        gap_reason = _NOT_IDENTIFIED if self._side is None else None
        chosen: dict[str, int] = {}
        if self._side is not None:
            chosen, gap_reason = self._label_players(k, t, image, people)
        if self._check.needs_identity:
            chosen, gap_reason = {}, self._check.reason

        for role, detector in self._airborne.items():
            if role in chosen:
                i = chosen[role]
                box = people[i].box
                airborne = detector.update(t, foot_heights[i], box[3] - box[1])
                people[i] = people[i].model_copy(update={"role": role, "airborne": airborne})
            else:
                detector.update(t, None, 0)

        for role, i in chosen.items():
            x, y = people[i].court_xy
            self._rows.append(
                {
                    "k": k,
                    "t": t,
                    "role": role,
                    "x": x,
                    "y": y,
                    "airborne": people[i].airborne,
                    "reason": None,
                }
            )
        if "me" in chosen:
            me = people[chosen["me"]]
            self._tracked += 1
            self._odometer.add(t, None if me.airborne else me.court_xy)
        else:
            self._rows.append(
                {
                    "k": k,
                    "t": t,
                    "role": "me",
                    "x": None,
                    "y": None,
                    "airborne": False,
                    "reason": gap_reason,
                }
            )
            self._odometer.add(t, None)
        self._processed += 1

        stats = self._state.stats.model_copy(
            update={
                "processed_frames": self._processed,
                "total_frames": max(self._state.stats.total_frames, self._processed),
                "me_tracked_pct": 100.0 * self._tracked / self._processed,
                "me_distance_m": self._odometer.distance_m,
                "me_speed_mps": self._odometer.speed_mps if "me" in chosen else None,
                "decode_ms": decode_ms,
                "detect_ms": detect_ms,
                "pose_ms": max(pose_ms, 0.0),
            }
        )
        frame = LiveFrame(
            run_id=self.run_id,
            seq=k,
            t=t,
            people=people,
            stats=stats,
            gap_reason=gap_reason,
            needs_identity=self._check.needs_identity,
        )
        return frame, stats

    def _process(self, backend: PoseBackend) -> None:
        durations: deque = deque(maxlen=30)
        last_state = 0.0
        part_start: float | None = None
        first_target = self._target(self._next_k)
        if first_target >= self._end - _EPS:
            return
        mark = time.perf_counter()
        first_sample = True
        frames = iter_frames(self.video.path, first_target)
        reached = self._last_t
        try:
            for t, raw in frames:
                reached = t
                if self._pause.is_set() or self._stop.is_set():
                    self._checkpoint()
                    mark = time.perf_counter()
                if t >= self._end - _EPS:
                    return
                if t < self._target(self._next_k) - _EPS:
                    continue
                image = to_bgr(raw)
                decode_ms = (time.perf_counter() - mark) * 1000
                k = self._next_k
                frame, stats = self._sample(backend, k, t, image, decode_ms)
                self._next_k = self._k_after(t)
                now = time.perf_counter()
                durations.append(now - mark)
                mark = now
                stats.process_fps = len(durations) / max(sum(durations), 1e-9)
                left = max(stats.total_frames - stats.processed_frames, 0)
                stats.eta_s = left / stats.process_fps
                self._write_rows()
                with self._lock:
                    self._state.stats = stats
                self._frames.put((frame, image))
                if first_sample:
                    # a question left unanswered before a stop or a kill is asked again
                    self._ask_now |= (
                        self.config.pause_on_end_change
                        and self._check.needs_identity
                        and not self._check.declined
                        and not self._click_waiting(t)
                    )
                    first_sample = False
                if self._ask_now:
                    self._ask_for_click(t)
                    mark = time.perf_counter()
                part_start = t if part_start is None else part_start
                if t - part_start >= PART_SECONDS - _EPS:
                    self._flush()
                    part_start = None
                if now - last_state >= STATE_EVERY_S:
                    self._set()
                    last_state = now
        finally:
            frames.close()
        # decoding ran out: was that well before what the file promised?
        promised = min(self._end, self.video.duration_s)
        if reached is None or reached < promised - max(1.0, 2.0 / self.config.sample_fps):
            self._ended_early = self.config.start_s if reached is None else reached

    def _run(self) -> None:
        try:
            self._set()
            self._restore()
            self._owns_out_dir = True
            self._save_state()
            first = self._target(self._next_k)
            if first < self._end - _EPS:
                sample, _ = frame_at(self.video.path, first)
                backend = self._load_backend(self._cut(sample))
                self._set(backend_used=backend.name)
                self._replay_clicks(backend)
                self._set(status="paused" if self._pause.is_set() else "running")
                self._process(backend)
            self._finish("done")
        except _Stopped:
            self._finish("stopped")
        except Exception as error:
            log.exception("live run %s failed", self.run_id)
            self._finish("failed", f"{type(error).__name__}: {error}")
        finally:
            self._frames.close()
            self._states.close()

    def _finish(self, status: str, error: str | None = None) -> None:
        stats = self._state.stats
        stats.eta_s = 0.0 if status == "done" else None
        early = self._ended_early if status == "done" else None
        if status == "done" and early is None:
            stats.total_frames = stats.processed_frames
        with self._lock:
            self._state.status = status
            self._state.ended_early_at_s = early
        # an out_dir that belongs to another run must not be touched
        if self._owns_out_dir:
            try:
                self._flush()
                # doubt that the run ended before settling is not saved as fact
                if self._check.doubts >= 2 and not self._check.needs_identity:
                    self._withdraw(self._check.doubt_from, self._check.reason)
                self._tentative.clear()
                self._apply_corrections()
                self._refresh_stats()
                self._save_state()
            except OSError as problem:
                log.exception("could not save the run")
                status, error = "failed", f"Could not save the run: {problem}"
        self._frames.drain(1.0)
        changes = {"status": status, "error": error}
        if early is not None:
            changes["message"] = (
                f"The video ended early, at {early:.1f} s of {self.video.duration_s:.1f} s. "
                "The file may be cut short or damaged."
            )
        elif status == "done":
            changes["message"] = "Finished"
        self._set(**changes)
