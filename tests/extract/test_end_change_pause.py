"""The engine waits for a click when it thinks the players changed ends."""

import json
import shutil

import pytest
from fakes import two_players
from test_engine import Run, click, rows_of, wait_for
from test_identity import A_HOME, B_HOME, CLICK_A, scene, swap_at, wrong_samples

from extract.appearance import MISSED_REASON, SWAP_REASON
from extract.engine import load_result
from extract.store import read_rows, read_state
from schemas.live import RunConfig

SWAP_S = 4.0
SCRIPT = swap_at(120)


def paused_run(tmp_path, script=SCRIPT, **config):
    video = scene(tmp_path, script)
    r = Run(video, tmp_path / "run", script=script, identity=CLICK_A, **config)
    r.run.start()
    wait_for(lambda: r.run.state.status == "paused" and r.frames)
    return video, r


def finish(r):
    assert r.run.join(30)
    state = r.run.state
    assert state.status == "done", state.error
    return state


def gaps(folder):
    return [(round(g.start_s, 1), round(g.end_s, 1), g.reason) for g in load_result(folder).gaps]


def test_it_pauses_itself_and_says_why(tmp_path):
    assert RunConfig().pause_on_end_change
    _, r = paused_run(tmp_path)
    state = r.run.state
    assert state.message == SWAP_REASON
    frame = r.frames[-1][0]
    assert frame.needs_identity and frame.gap_reason == SWAP_REASON
    assert state.stats.processed_frames == 44  # 4 samples of doubt, then it waits
    sent = len(r.frames)
    r.run._stop.wait(0.2)
    assert len(r.frames) == sent and r.run.state.status == "paused"
    r.run.stop()
    assert r.run.join(10)


def test_a_click_on_the_paused_frame_loses_only_the_withdrawn_samples(tmp_path):
    _, r = paused_run(tmp_path)
    r.run.set_identity(click(r.frames[-1][0].t, *B_HOME))
    r.run.resume()
    finish(r)
    assert gaps(tmp_path / "run") == [(SWAP_S, 4.4, SWAP_REASON)]
    assert all(
        (row["x"], row["y"]) == pytest.approx(B_HOME)
        for row in read_rows(tmp_path / "run")
        if row["role"] == "me" and row["t"] > 4.4
    )


def test_resuming_without_a_click_carries_on_as_a_gap_without_asking_again(tmp_path):
    _, r = paused_run(tmp_path)
    r.run.resume()
    finish(r)
    assert gaps(tmp_path / "run") == [(SWAP_S, 12.0, SWAP_REASON)]
    assert [s.status for s in r.states].count("paused") >= 1
    statuses = [s.status for s in r.states]
    assert "paused" not in statuses[statuses.index("running", statuses.index("paused")) :]


def test_a_later_separate_doubt_pauses_again(tmp_path):
    script = swap_at(90, back_at=180)
    again = lambda n: script(n) if n < 270 else [B_HOME, A_HOME]  # noqa: E731
    _, r = paused_run(tmp_path, script=again)
    assert r.frames[-1][0].t == pytest.approx(3.3, abs=0.01)
    r.run.resume()  # no click: it clears by itself when you are back
    wait_for(lambda: r.run.state.status == "paused" and r.frames[-1][0].t > 8)
    assert r.frames[-1][0].t == pytest.approx(9.3, abs=0.01)
    r.run.resume()
    finish(r)
    assert wrong_samples(tmp_path / "run", 9.0) == []


def test_off_means_no_pause(tmp_path):
    video = scene(tmp_path, SCRIPT)
    r = Run(video, tmp_path / "run", script=SCRIPT, identity=CLICK_A, pause_on_end_change=False)
    r.finish()
    assert r.run.state.status == "done"
    assert "paused" not in [s.status for s in r.states]


@pytest.mark.parametrize("answer", ["passed to the new run", "set while stopped", "while paused"])
def test_stop_then_resume_with_a_click(tmp_path, answer):
    video, first = paused_run(tmp_path)
    answer_click = click(first.frames[-1][0].t, *B_HOME)
    if answer == "while paused":
        first.run.set_identity(answer_click)
    first.run.stop()
    assert first.run.join(10)
    if answer == "set while stopped":
        first.run.set_identity(answer_click)
    identity = answer_click if answer == "passed to the new run" else None
    second = Run(video, tmp_path / "run", script=SCRIPT, identity=identity)
    second.run.start()
    finish(second)
    assert gaps(tmp_path / "run") == [(SWAP_S, 4.4, SWAP_REASON)]


def test_stop_then_resume_without_a_click_asks_again_once(tmp_path):
    video, first = paused_run(tmp_path)
    first.run.stop()
    assert first.run.join(10)
    second = Run(video, tmp_path / "run", script=SCRIPT, identity=None)
    second.run.start()
    wait_for(lambda: second.run.state.status == "paused" and second.frames)
    assert second.frames[-1][0].needs_identity
    assert second.run.state.message == SWAP_REASON
    second.run.resume()
    finish(second)
    assert gaps(tmp_path / "run") == [(SWAP_S, 12.0, SWAP_REASON)]


def test_having_carried_on_it_is_not_asked_again_after_a_restart(tmp_path):
    video = scene(tmp_path, SCRIPT)
    first = Run(
        video,
        tmp_path / "run",
        script=SCRIPT,
        identity=CLICK_A,
        hook=lambda n: n == 240 and first.run.stop(),
    )
    first.run.start()
    wait_for(lambda: first.run.state.status == "paused")
    first.run.resume()
    assert first.run.join(10)
    second = Run(video, tmp_path / "run", script=SCRIPT, identity=None)
    second.finish()
    assert second.run.state.status == "done"
    assert "paused" not in [s.status for s in second.states]


@pytest.mark.parametrize("clicked", [True, False])
def test_hard_kill_while_paused(tmp_path, clicked):
    video, first = paused_run(tmp_path)
    if clicked:
        first.run.set_identity(click(first.frames[-1][0].t, *B_HOME))
    wait_for(lambda: len(rows_of(tmp_path / "run")) >= 84)
    shutil.copytree(tmp_path / "run", tmp_path / "killed")  # the disk as a kill would leave it
    first.run.stop()
    assert first.run.join(10)
    second = Run(video, tmp_path / "killed", script=SCRIPT, identity=None)
    second.run.start()
    if not clicked:
        wait_for(lambda: second.run.state.status == "paused" and second.frames)
        second.run.set_identity(click(second.frames[-1][0].t, *B_HOME))
        second.run.resume()
    finish(second)
    end = 4.4 if clicked else 4.5  # asking again costs the one sample it was asked on
    assert gaps(tmp_path / "killed") == [(SWAP_S, end, SWAP_REASON)]


def test_a_missed_click_asks_again_and_leaves_the_question_open(tmp_path):
    _, r = paused_run(tmp_path)
    r.run.set_identity(click(r.frames[-1][0].t, 0.2, 12.0))
    r.run.resume()
    wait_for(lambda: r.run.state.status == "paused" and r.run.state.message == MISSED_REASON)
    assert r.frames[-1][0].needs_identity
    r.run.resume()
    finish(r)
    assert r.frames[-1][0].needs_identity
    assert not [row for row in read_rows(tmp_path / "run") if row["x"] and row["t"] >= SWAP_S]


def test_runs_saved_before_this_setting_still_load(tmp_path):
    video = scene(tmp_path, two_players)
    Run(video, tmp_path / "run", end_s=2).finish()
    path = tmp_path / "run" / "state.json"
    saved = read_state(tmp_path / "run")
    del saved["config"]["pause_on_end_change"], saved["applied"]
    for key in ("declined", "alike"):
        del saved["identity_check"][key]
    path.write_text(json.dumps(saved), encoding="utf-8")
    assert load_result(tmp_path / "run").tracked_pct == 100
    assert RunConfig(**saved["config"]).pause_on_end_change
    state = Run(video, tmp_path / "run", identity=None).finish()
    assert state.status == "done", state.error
    assert state.stats.me_tracked_pct == 100
