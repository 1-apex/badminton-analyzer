"""A stand-in for ``extract.engine`` that follows the PLAN.md contract.

Test videos are tiny files starting with ``MAGIC``; anything else fails to probe.
"""

import hashlib
from pathlib import Path

from schemas.live import (
    CalibrationResult,
    CourtLine,
    CourtPointDef,
    LiveFrame,
    LiveStats,
    Person,
    RunResult,
    RunState,
    TrackPoint,
)

MAGIC = b"FAKEVIDEO"
JPEG = b"\xff\xd8\x00fake-jpeg\xff\xd9"


def stats(processed: int = 0) -> LiveStats:
    return LiveStats(
        processed_frames=processed, total_frames=100, process_fps=5, eta_s=3.5,
        me_tracked_pct=90, me_distance_m=1.5, me_speed_mps=2.0,
        decode_ms=1, detect_ms=2, pose_ms=3,
    )  # fmt: skip


def frame(
    run_id: str, seq: int, court_xy=(1.2, 3.4), airborne=False, needs_identity=False
) -> LiveFrame:
    person = Person(
        box=(1, 2, 30, 40), keypoints=[(1.0, 2.0, 0.9)] * 26, role="me",
        foot_px=(15.0, 40.0), court_xy=court_xy, airborne=airborne,
    )  # fmt: skip
    return LiveFrame(
        run_id=run_id, seq=seq, t=seq / 10, people=[] if needs_identity else [person],
        stats=stats(seq), gap_reason="ends?" if needs_identity else None,
        needs_identity=needs_identity,
    )  # fmt: skip


class FakeRun:
    def __init__(
        self, run_id, video, calibration, config, identity, out_dir, on_frame, on_state
    ) -> None:
        self.run_id, self.video, self.config = run_id, video, config
        self.identity, self.out_dir = identity, out_dir
        self.on_frame, self.on_state = on_frame, on_state
        self.clicks = []
        # Like the real engine, what was detected is restored from the run folder on resume.
        self.clothing_marker = Path(out_dir) / "clothing.marker"
        self.clothing_too_alike = self.clothing_marker.exists()
        self.state = self._state("loading_models")

    def _state(self, status: str) -> RunState:
        return RunState(
            id=self.run_id, video_id=self.video.id, status=status, config=self.config,
            message=f"fake {status}", error=None, stats=stats(), backend_used="fake",
            clothing_too_alike=self.clothing_too_alike,
        )  # fmt: skip

    def emit(self, status: str) -> None:
        self.state = self._state(status)
        self.on_state(self.state)

    def notice_clothing(self) -> None:
        self.clothing_too_alike = True
        self.clothing_marker.touch()
        self.emit(self.state.status)

    def start(self) -> None:
        self.emit("running")

    def pause(self) -> None:
        self.emit("paused")

    def resume(self) -> None:
        self.emit("running")

    def stop(self) -> None:
        self.emit("stopped")

    def set_identity(self, click) -> None:
        self.clicks.append(click)


class FakeEngine:
    def __init__(self) -> None:
        self.runs: list[FakeRun] = []
        # What the engine has on disk, per run folder name: [(t, x, y, airborne), ...]
        self.saved: dict[str, list[tuple]] = {}
        self.corrections: list = []

    def probe(self, path):
        from schemas.live import VideoInfo

        path = Path(path)
        if not path.read_bytes().startswith(MAGIC):
            raise ValueError("Invalid data found when processing input")
        return VideoInfo(
            id=hashlib.sha1(str(path).encode()).hexdigest()[:12], name=path.name, path=str(path),
            width=1920, height=1080, duration_s=60, codec="h264", avg_fps=30,
            is_vfr=False, rotation=0, is_demo=path.parent.name == "demo",
        )  # fmt: skip

    def read_frame(self, path, t):
        return JPEG, t + 0.01

    def court_points(self):
        return [
            CourtPointDef(id=f"p{i}", label=f"Point {i}", instruction="Click it", x=i, y=i)
            for i in range(6)
        ]

    def calibrate(self, points, width, height):
        ok = len(points) >= 4
        return CalibrationResult(
            ok=ok,
            homography=[[1, 0, 0], [0, 1, 0], [0, 0, 1]] if ok else None,
            lines=[CourtLine(name="baseline", points=[(0, 0), (width, height)])] if ok else [],
            rms_error_m=0.02 if ok else None,
            max_error_m=0.03 if ok else None,
            held_out_error_m=0.04 if len(points) > 4 else None,
            warnings=[] if ok else ["Need 4 points"],
        )

    def LiveRun(self, *args):  # noqa: N802 - mirrors the engine's class name
        run = FakeRun(*args)
        self.runs.append(run)
        return run

    def apply_correction(self, out_dir, wrong_from, wrong_to=None):
        name = Path(out_dir).name
        self.corrections.append((name, wrong_from, wrong_to))
        upto = float("inf") if wrong_to is None else wrong_to
        self.saved[name] = [
            row for row in self.saved.get(name, []) if not wrong_from <= row[0] <= upto
        ]
        return self.load_result(out_dir)

    def saved_stats(self, out_dir, stats):
        result = self.load_result(out_dir)
        rows = len(self.saved.get(Path(out_dir).name, []))
        return stats.model_copy(
            update={
                "processed_frames": rows,
                "total_frames": max(stats.total_frames, rows),
                "me_tracked_pct": result.tracked_pct,
                "me_distance_m": result.distance_m,
            }
        )

    def load_result(self, out_dir):
        name = Path(out_dir).name
        if name not in self.saved and not (Path(out_dir) / "done.marker").exists():
            raise FileNotFoundError(out_dir)
        points = [
            TrackPoint(t=t, x=x, y=y, airborne=up) for t, x, y, up in self.saved.get(name, [])
        ]
        return RunResult(
            run_id=name, points=points, gaps=[], distance_m=2.5, tracked_pct=75, heatmap=[[0]]
        )
