import time

import numpy as np
import pytest
from fakes import (
    HEIGHT,
    FakeBackend,
    calibration,
    pixel,
    two_players,
    write_video,
)

from extract.engine import LiveRun, load_result, probe
from extract.store import read_rows
from schemas.live import IdentityClick, RunConfig

FRAMES = 360  # 12 s at 30 fps


@pytest.fixture(scope="module")
def video(tmp_path_factory):
    path = write_video(tmp_path_factory.mktemp("v") / "v.mkv", [i / 30 for i in range(FRAMES)])
    return probe(path)


def click(t: float, x: float, y: float) -> IdentityClick:
    u, v = pixel(x, y)
    return IdentityClick(t=t, px=float(u), py=float(v - 0.03 * HEIGHT))


NEAR_CLICK = click(0, 3.05, 3.0)


class Run:
    def __init__(
        self,
        video,
        out_dir,
        script=two_players,
        identity=NEAR_CLICK,
        hook=None,
        on_frame=None,
        **config,
    ):
        self.backend = FakeBackend(script, hook)
        self.frames, self.states = [], []
        self.run = LiveRun(
            "r1",
            video,
            calibration(),
            RunConfig(**config),
            identity,
            out_dir,
            on_frame or (lambda frame, jpeg: self.frames.append((frame, jpeg))),
            self.states.append,
            backend_factory=self.backend.factory,
        )

    def finish(self):
        self.run.start()
        assert self.run.join(30)
        return self.run.state


def test_complete_run(video, tmp_path):
    r = Run(video, tmp_path)
    state = r.finish()
    assert state.status == "done", state.error
    assert state.backend_used == "fake"
    assert state.stats.processed_frames == state.stats.total_frames == 120
    assert state.stats.me_tracked_pct == 100
    assert state.stats.me_distance_m == 0
    assert [s.status for s in r.states][0] == "loading_models"
    assert r.states[-1].status == "done"
    result = load_result(tmp_path)
    assert result.run_id == "r1" and result.tracked_pct == 100 and not result.gaps
    np.testing.assert_allclose([(p.x, p.y) for p in result.points], [(3.05, 3.0)] * 120, atol=1e-6)
    assert sum(map(sum, result.heatmap)) == 120
    assert (len(result.heatmap), len(result.heatmap[0])) == (27, 13)
    frame, jpeg = r.frames[-1]
    assert jpeg[:2] == b"\xff\xd8"
    assert [p.role for p in frame.people] == ["me", "opponent", "other"]
    assert frame.people[2].court_xy is None and frame.gap_reason is None


def test_sampling_takes_the_first_frame_at_each_step(tmp_path_factory, tmp_path):
    times = [0, 0.02, 0.11, 0.15, 0.62, 0.66, 0.71, 0.80, 0.93]
    path = write_video(tmp_path_factory.mktemp("s") / "s.mkv", times)
    r = Run(probe(path), tmp_path, sample_fps=10, end_s=0.9)
    assert r.finish().status == "done"
    got = [row["t"] for row in read_rows(tmp_path) if row["role"] == "me"]
    assert got == pytest.approx([0, 0.11, 0.62, 0.71, 0.80])


def test_start_and_end_range(video, tmp_path):
    r = Run(video, tmp_path, start_s=2, end_s=4, sample_fps=5)
    state = r.finish()
    assert state.stats.total_frames == 10
    assert [p.t for p in load_result(tmp_path).points] == pytest.approx(
        np.arange(2, 4, 0.2), abs=2e-3
    )


def swapping(n: int):
    """Near player A and far player B swap ends at frame 180 (6 s)."""
    a, b = (2.0, 3.0), (4.0, 10.0)
    return [a, b] if n < 180 else [(4.0, 10.0), (2.0, 3.0)]


def test_identity_follows_the_side_until_the_next_click(video, tmp_path):
    clicks = [click(0, 2.0, 3.0), click(8.0, 4.0, 10.0)]
    Run(video, tmp_path, script=swapping, identity=clicks).finish()
    mine = {round(p.t, 1): (p.x, p.y) for p in load_result(tmp_path).points}
    assert mine[5.0] == pytest.approx((2.0, 3.0), abs=1e-6)
    # after the change of ends and before the click, the side rule still says "near"
    assert mine[7.0] == pytest.approx((2.0, 3.0), abs=1e-6)
    assert mine[9.0] == pytest.approx((4.0, 10.0), abs=1e-6)


def test_gaps_have_reasons(video, tmp_path):
    def script(n):
        if 90 <= n < 150:
            return [(3.05, 10.0)]  # you are not seen
        if 210 <= n < 270:
            return [(2.0, 3.0), (4.0, 3.0), (3.05, 10.0)]  # two on your side
        return two_players(n)

    Run(video, tmp_path, script=script, identity=click(1.0, 3.05, 3.0)).finish()
    gaps = load_result(tmp_path).gaps
    spans = [(round(g.start_s, 1), round(g.end_s, 1), g.reason.split(":")[0]) for g in gaps]
    assert spans == [
        (0.0, 1.0, "not identified yet"),
        (3.0, 5.0, "no one seen on your side"),
        (7.0, 9.0, "more than one person on your side"),
    ]


def test_click_on_nobody_is_a_gap(video, tmp_path):
    nobody = IdentityClick(t=0, px=5, py=5)
    state = Run(video, tmp_path, identity=nobody, pause_on_end_change=False).finish()
    assert state.stats.me_tracked_pct == 0
    assert "did not match" in load_result(tmp_path).gaps[0].reason


def test_a_first_click_on_nobody_pauses_and_asks(video, tmp_path):
    r = Run(video, tmp_path, identity=IdentityClick(t=0, px=5, py=5))
    r.run.start()
    wait_for(lambda: r.run.state.status == "paused" and r.frames)
    assert "did not match" in r.run.state.message
    assert r.frames[-1][0].needs_identity and r.run.state.stats.processed_frames == 1
    r.run.set_identity(click(0.0, 3.05, 3.0))
    r.run.resume()
    assert r.run.join(30)
    assert r.run.state.status == "done"
    assert r.run.state.stats.processed_frames == 120
    assert len(load_result(tmp_path).points) == 119


def test_no_click_means_nobody_is_me(video, tmp_path):
    state = Run(video, tmp_path, identity=None).finish()
    assert state.status == "done" and state.stats.me_tracked_pct == 0


def rows_of(folder):
    return [(r["k"], r["t"], r["role"], r["x"], r["y"]) for r in read_rows(folder)]


def pacing(n: int):
    return [(1.0 + 4.0 * abs((n % 120) / 60 - 1), 3.0), (3.05, 10.0)]


def test_stop_then_resume_has_no_duplicates_or_holes(video, tmp_path):
    start = click(0, 5.0, 3.0)
    Run(video, tmp_path / "whole", script=pacing, identity=start).finish()
    first = Run(
        video,
        tmp_path / "cut",
        script=pacing,
        identity=start,
        hook=lambda n: n == 195 and first.run.stop(),
    )
    assert first.finish().status == "stopped"
    done = len({k for k, *_ in rows_of(tmp_path / "cut")})
    assert 0 < done < 120
    second = Run(video, tmp_path / "cut", script=pacing, identity=None)
    state = second.finish()
    assert state.status == "done", state.error
    assert rows_of(tmp_path / "cut") == rows_of(tmp_path / "whole")
    assert state.stats.processed_frames == 120
    assert state.stats.me_distance_m == pytest.approx(
        load_result(tmp_path / "whole").distance_m, abs=1e-9
    )
    assert second.frames[-1][0].seq == 119


def test_resume_after_a_kill_uses_the_last_complete_part(video, tmp_path):
    Run(video, tmp_path).finish()
    whole = rows_of(tmp_path)
    parts = sorted(tmp_path.glob("part-*.parquet"))
    assert len(parts) == 2  # one every 10 s of video
    parts[-1].unlink()
    (tmp_path / "part-00000100.parquet.tmp").write_bytes(b"half written")
    assert Run(video, tmp_path, identity=None).finish().status == "done"
    assert rows_of(tmp_path) == whole


def test_starting_a_finished_run_again_changes_nothing(video, tmp_path):
    Run(video, tmp_path, end_s=2).finish()
    before = rows_of(tmp_path)
    state = Run(video, tmp_path, end_s=2, identity=None).finish()
    assert state.status == "done"
    assert state.stats.processed_frames == state.stats.total_frames == 20
    assert state.stats.me_tracked_pct == 100
    assert rows_of(tmp_path) == before


def test_reading_results_during_a_run_does_not_break_it(video, tmp_path):
    r = Run(video, tmp_path, hook=lambda n: time.sleep(0.002))
    r.run.start()
    while r.run.state.status not in ("done", "failed"):
        if (tmp_path / "state.json").exists():
            load_result(tmp_path)
    assert r.run.join(10)
    assert r.run.state.status == "done", r.run.state.error


def test_resume_refuses_different_settings(video, tmp_path):
    Run(video, tmp_path, end_s=2).finish()
    before = rows_of(tmp_path)
    state = Run(video, tmp_path, sample_fps=5).finish()
    assert state.status == "failed" and "sample_fps" in state.error
    assert rows_of(tmp_path) == before


def wait_for(condition, timeout=10):
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.005)


def test_pause_resume_stop(video, tmp_path):
    seen = []
    r = Run(video, tmp_path, hook=lambda n: (seen.append(n), time.sleep(0.02)))
    r.run.start()
    wait_for(lambda: len(seen) > 3)
    r.run.pause()
    assert r.run.state.status == "paused"
    time.sleep(0.1)
    held = len(seen)
    time.sleep(0.2)
    assert len(seen) == held
    r.run.resume()
    wait_for(lambda: len(seen) > held + 3)
    r.run.pause()
    r.run.stop()
    assert r.run.join(5)
    assert r.run.state.status == "stopped"
    assert load_result(tmp_path).points


def test_errors_become_a_failed_state(video, tmp_path):
    def explode(n):
        if n > 30:
            raise RuntimeError("model blew up")

    r = Run(video, tmp_path, hook=explode)
    state = r.finish()
    assert state.status == "failed" and state.error == "RuntimeError: model blew up"
    assert r.states[-1].status == "failed"
    assert load_result(tmp_path).points  # what was done is kept


def test_bad_callbacks_cannot_crash_or_stall(video, tmp_path):
    calls = []

    def bad(frame, jpeg):
        calls.append(frame.seq)
        time.sleep(0.3)
        raise ValueError("browser went away")

    started = time.monotonic()
    state = Run(video, tmp_path, on_frame=bad).finish()
    assert state.status == "done"
    assert state.stats.processed_frames == 120
    assert 0 < len(calls) < 60  # stale frames were dropped, not queued
    assert time.monotonic() - started < 20


def test_needs_a_calibration(video, tmp_path):
    bad = calibration().model_copy(update={"ok": False, "homography": None})
    with pytest.raises(ValueError):
        LiveRun("r", video, bad, RunConfig(), None, tmp_path, print, print)
