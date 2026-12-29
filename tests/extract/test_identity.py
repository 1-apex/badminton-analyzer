"""The clothing check that catches a change of ends (DECISIONS 15)."""

import time

import numpy as np
import pytest
from fakes import painter, two_players, write_video
from test_engine import FRAMES, Run, click, wait_for

from extract.appearance import (
    CORRECTED_REASON,
    LOST_REASON,
    LOST_S,
    SIMILAR_MESSAGE,
    SWAP_REASON,
    IdentityCheck,
    distance,
    reference_colour,
    signature,
)
from extract.engine import apply_correction, load_result, probe, saved_stats
from extract.looks import Profile, look_of
from extract.store import read_rows

RED_BLACK = ((40, 40, 210), (25, 25, 25))
WHITE_BLUE = ((225, 225, 225), (170, 80, 20))
NAVY = ((90, 40, 30), (25, 25, 25))
A_HOME, B_HOME = (2.0, 3.0), (4.0, 10.0)
CLICK_A = click(0, *A_HOME)


def swap_at(frame: int, back_at: int = 10**9):
    """A (you) and B exchange places at ``frame``, and again at ``back_at``."""

    def script(n: int):
        return [B_HOME, A_HOME] if frame <= n < back_at else [A_HOME, B_HOME]

    return script


# painting and encoding a video is the slow part: each distinct scene is made once, and only
# the frames the engine will sample (every third of 30 a second) are drawn
_SCENES: dict = {}


def scene(tmp_path, script, outfits=(RED_BLACK, WHITE_BLUE), light=lambda i: 1.0):
    numbers = range(0, FRAMES, 3)  # scripts and hooks count in frames at 30 a second
    key = (tuple(outfits), tuple((tuple(script(n)), light(n)) for n in numbers))
    if key not in _SCENES:
        paint = painter(script, list(outfits), light)
        path = write_video(
            tmp_path / "v.mkv", [n / 30 for n in numbers], paint=lambda i: paint(3 * i)
        )
        _SCENES[key] = probe(path)
    return _SCENES[key]


def wrong_samples(folder, swapped_from_s: float, swapped_to_s: float = 1e9) -> list:
    """Rows that give a label to the person standing where the other role should not be."""
    wrong = []
    for row in read_rows(folder):
        if row["x"] is None:
            continue
        swapped = swapped_from_s - 1e-3 <= row["t"] < swapped_to_s - 1e-3
        # while swapped, anyone labelled by the side rule is the other player
        if swapped:
            wrong.append((row["t"], row["role"]))
    return wrong


@pytest.mark.parametrize("swap_frame", [180, 294])  # inside a part, and across a part edge
def test_change_of_ends_is_a_gap_with_no_wrong_samples(tmp_path, swap_frame):
    script = swap_at(swap_frame)
    r = Run(
        scene(tmp_path, script),
        tmp_path / "run",
        script=script,
        identity=CLICK_A,
        pause_on_end_change=False,
    )
    state = r.finish()
    assert state.status == "done", state.error
    assert wrong_samples(tmp_path / "run", swap_frame / 30) == []
    result = load_result(tmp_path / "run")
    assert [(round(g.start_s, 1), g.reason) for g in result.gaps] == [
        (round(swap_frame / 30, 1), SWAP_REASON)
    ]
    assert result.gaps[0].end_s == pytest.approx(12.0, abs=0.05)
    assert len(result.points) == swap_frame // 3
    assert state.stats.me_tracked_pct == pytest.approx(result.tracked_pct)


def test_the_flag_is_raised_and_a_click_clears_it(tmp_path):
    script = swap_at(180)
    clicks = [CLICK_A, click(8.0, *B_HOME)]
    r = Run(
        scene(tmp_path, script),
        tmp_path / "run",
        script=script,
        identity=None,
        pause_on_end_change=False,
    )
    for one in clicks:
        r.run.set_identity(one)
    frames = []
    r.run._on_frame = lambda frame, jpeg: frames.append(frame)
    r.backend.hook = lambda n: n % 30 == 0 and time.sleep(0.05)  # let frames arrive
    state = r.finish()
    assert state.status == "done", state.error
    assert any(f.needs_identity and f.gap_reason == SWAP_REASON for f in frames)
    assert not frames[-1].needs_identity
    mine = {round(p.t, 1): (p.x, p.y) for p in load_result(tmp_path / "run").points}
    assert mine[9.0] == pytest.approx(B_HOME, abs=1e-6)
    assert wrong_samples(tmp_path / "run", 6.0, 8.0) == []


def test_it_clears_itself_when_you_are_back(tmp_path):
    script = swap_at(150, back_at=240)
    Run(
        scene(tmp_path, script),
        tmp_path / "run",
        script=script,
        identity=CLICK_A,
        pause_on_end_change=False,
    ).finish()
    assert wrong_samples(tmp_path / "run", 5.0, 8.0) == []
    result = load_result(tmp_path / "run")
    assert len(result.gaps) == 1
    assert result.gaps[0].start_s == pytest.approx(5.0, abs=0.01)
    assert 8.0 <= result.gaps[0].end_s <= 8.6  # a few samples to be sure


def test_similar_clothing_says_so_and_makes_no_false_gap(tmp_path):
    video = scene(tmp_path, two_players, outfits=(NAVY, NAVY))
    r = Run(video, tmp_path / "run")
    state = r.finish()
    assert [s.message for s in r.states].count(SIMILAR_MESSAGE) >= 1
    assert state.stats.me_tracked_pct == 100
    assert not load_result(tmp_path / "run").gaps


def test_too_alike_stays_on_the_state_through_messages_stop_and_resume(tmp_path):
    video = scene(tmp_path, two_players, outfits=(NAVY, NAVY))
    first = Run(video, tmp_path / "run", hook=lambda n: n == 150 and first.run.stop())
    first.run.set_identity(click(3.0, 3.05, 3.0))  # a later click brings a later message
    state = first.finish()
    assert state.status == "stopped" and state.clothing_too_alike
    flags = [s.clothing_too_alike for s in first.states]
    assert flags == sorted(flags) and not flags[0]  # once on, never off again
    assert first.states[-1].message != SIMILAR_MESSAGE  # a later message replaced it

    second = Run(video, tmp_path / "run", identity=None)
    assert second.run.state.clothing_too_alike
    state = second.finish()
    assert state.status == "done" and state.clothing_too_alike
    assert all(s.clothing_too_alike for s in second.states)


def test_a_click_that_tells_the_outfits_apart_clears_it(tmp_path):
    def light(i: int) -> float:
        return 1.0

    plain = painter(two_players, [NAVY, NAVY], light)
    changed = painter(two_players, [RED_BLACK, NAVY], light)
    path = write_video(
        tmp_path / "v.mkv",
        [i / 10 for i in range(FRAMES // 3)],
        paint=lambda i: changed(3 * i) if i >= 50 else plain(3 * i),
    )
    r = Run(probe(path), tmp_path / "run")
    r.run.set_identity(click(6.0, 3.05, 3.0))
    state = r.finish()
    assert state.status == "done" and not state.clothing_too_alike
    assert any(s.clothing_too_alike for s in r.states)


def test_lighting_change_makes_no_false_gap(tmp_path):
    def light(i: int) -> float:
        return 1.0 if i < 120 else 0.55 if i < 240 else 1.15

    video = scene(tmp_path, two_players, light=light)
    state = Run(video, tmp_path / "run").finish()
    assert state.stats.me_tracked_pct == 100
    assert not load_result(tmp_path / "run").gaps


def test_stepping_across_the_net_and_back(tmp_path):
    def script(n: int):
        return [(2.0, 7.6) if 150 <= n < 195 else A_HOME, B_HOME]

    Run(
        scene(tmp_path, script),
        tmp_path / "run",
        script=script,
        identity=CLICK_A,
        pause_on_end_change=False,
    ).finish()
    rows = read_rows(tmp_path / "run")
    across = [r for r in rows if r["x"] is not None and 5.0 <= r["t"] < 6.5]
    assert not [r for r in across if r["role"] == "me"]
    assert not [r for r in across if r["role"] == "opponent" and r["x"] == pytest.approx(2.0)]
    mine = [r for r in rows if r["role"] == "me" and r["t"] >= 7.0]
    assert all(r["x"] == pytest.approx(2.0) and r["y"] == pytest.approx(3.0) for r in mine)


def test_signatures_survive_a_resume(tmp_path):
    script = swap_at(240)
    video = scene(tmp_path, script)
    first = Run(
        video,
        tmp_path / "run",
        script=script,
        identity=CLICK_A,
        pause_on_end_change=False,
        hook=lambda n: n == 150 and first.run.stop(),
    )
    assert first.finish().status == "stopped"
    second = Run(video, tmp_path / "run", script=script, identity=None, pause_on_end_change=False)
    assert second.run.state.stats.processed_frames == 50  # saved counts before any model
    assert second.run.state.stats.me_tracked_pct == 100
    assert second.finish().status == "done"
    assert wrong_samples(tmp_path / "run", 8.0) == []
    assert load_result(tmp_path / "run").gaps[-1].reason == SWAP_REASON


def test_a_resume_while_waiting_for_a_click_keeps_waiting(tmp_path):
    script = swap_at(120)
    video = scene(tmp_path, script)
    first = Run(
        video,
        tmp_path / "run",
        script=script,
        identity=CLICK_A,
        pause_on_end_change=False,
        hook=lambda n: n == 210 and first.run.stop(),
    )
    first.finish()
    second = Run(video, tmp_path / "run", script=script, identity=None, pause_on_end_change=False)
    second.finish()
    assert second.frames[-1][0].needs_identity
    assert wrong_samples(tmp_path / "run", 4.0) == []


def test_doubt_left_open_at_the_end_is_not_saved_as_fact(tmp_path):
    script = swap_at(FRAMES - 8)
    Run(
        scene(tmp_path, script),
        tmp_path / "run",
        script=script,
        identity=CLICK_A,
        pause_on_end_change=False,
    ).finish()
    assert wrong_samples(tmp_path / "run", (FRAMES - 8) / 30) == []


def keypoints_for(x1, y1, x2, y2):
    from fakes import FakeBackend

    keypoints, scores = FakeBackend(lambda n: []).pose(None, np.array([[x1, y1, x2, y2]]))
    return [
        (float(x), float(y), float(s)) for (x, y), s in zip(keypoints[0], scores[0], strict=True)
    ]


def test_signature_ignores_overall_brightness_and_needs_a_clear_torso():
    image = np.full((200, 200, 3), (70, 110, 90), np.uint8)
    image[40:100, 80:120], image[100:190, 80:120] = RED_BLACK
    keypoints = keypoints_for(80, 20, 120, 190)
    bright = signature(image, keypoints, reference_colour(image))
    dim = (image * 0.6).astype(np.uint8)
    assert distance(bright, signature(dim, keypoints, reference_colour(dim))) < 0.25
    other = image.copy()
    other[40:100, 80:120], other[100:190, 80:120] = WHITE_BLUE
    assert distance(bright, signature(other, keypoints, reference_colour(other))) > 0.5
    unsure = [(x, y, 0.2) for x, y, _ in keypoints]
    assert signature(image, unsure, reference_colour(image)) is None
    check = IdentityCheck()
    check.click(bright)
    assert IdentityCheck.from_dict(check.to_dict()).to_dict() == check.to_dict()


# someone who is neither player
GREEN = ((60, 200, 60), (200, 200, 200))
BESIDE_A, OFF_COURT = (4.0, 3.0), (8.7, 3.0)
TRIO = (RED_BLACK, WHITE_BLUE, GREEN)


def intruder_after(frame: int):
    """You leave at frame 150; a third person stands on your half from ``frame``."""

    def script(n: int):
        if n < 150:
            return [A_HOME, B_HOME, OFF_COURT]
        return [(8.7, 2.0), B_HOME, OFF_COURT if n < frame else (4.5, 2.5)]

    return script


def my_rows_near(folder, place):
    return [
        r
        for r in read_rows(folder)
        if r["role"] == "me"
        and r["x"] is not None
        and np.hypot(r["x"] - place[0], r["y"] - 2.5) < 1
    ]


def test_a_third_person_is_never_you_and_after_a_while_you_are_asked(tmp_path):
    script = intruder_after(180)
    video = scene(tmp_path, script, outfits=TRIO)
    r = Run(video, tmp_path / "run", script=script, identity=CLICK_A)
    r.run.start()
    wait_for(lambda: r.run.state.status == "paused" and r.frames)
    assert r.run.state.message == LOST_REASON
    assert r.frames[-1][0].needs_identity
    assert r.frames[-1][0].t == pytest.approx(6.0 + LOST_S, abs=0.2)
    r.run.resume()
    assert r.run.join(30)
    assert my_rows_near(tmp_path / "run", (4.5, 2.5)) == []
    assert load_result(tmp_path / "run").gaps[-1].reason == LOST_REASON


def test_you_are_picked_up_again_without_a_click_when_you_come_back(tmp_path):
    def script(n: int):
        return [(8.7, 2.0) if 150 <= n < 210 else A_HOME, B_HOME, BESIDE_A]

    video = scene(tmp_path, script, outfits=TRIO)
    r = Run(video, tmp_path / "run", script=script, identity=CLICK_A)
    state = r.finish()
    assert state.status == "done"
    assert "paused" not in [s.status for s in r.states]  # away less than the 3 s limit
    rows = [x for x in read_rows(tmp_path / "run") if x["role"] == "me"]
    assert all(x["x"] is None for x in rows if 5.0 <= x["t"] < 7.0)
    assert all(x["x"] == pytest.approx(2.0) for x in rows if x["t"] >= 7.0 or x["t"] < 5.0)


@pytest.mark.parametrize("outfits", [(NAVY, NAVY, NAVY), (RED_BLACK, WHITE_BLUE, RED_BLACK)])
def test_a_bystander_dressed_like_you_does_not_get_your_track(tmp_path, outfits):
    def script(n: int):
        return [A_HOME, B_HOME, BESIDE_A]

    def missed(n: int):
        return [(8.7, 2.0) if 150 <= n < 162 else A_HOME, B_HOME, BESIDE_A]

    video = scene(tmp_path, script, outfits=outfits)
    r = Run(video, tmp_path / "run", script=missed, identity=CLICK_A, pause_on_end_change=False)
    r.finish()
    assert not [
        x
        for x in read_rows(tmp_path / "run")
        if x["role"] == "me" and x["x"] == pytest.approx(BESIDE_A[0])
    ]


def test_saying_that_was_not_me_withdraws_the_earlier_rows(tmp_path):
    video = scene(tmp_path, two_players)
    wrong = click(0, 3.05, 9.7)  # the opponent
    right = click(6.0, 3.05, 3.0).model_copy(update={"wrong_from": 0.0})
    r = Run(video, tmp_path / "run", identity=wrong, pause_on_end_change=False)
    r.run.set_identity(right)
    state = r.finish()
    rows = read_rows(tmp_path / "run")
    assert not [x for x in rows if x["t"] < 6.0 and x["x"] is not None]
    assert all(x["y"] == pytest.approx(3.0) for x in rows if x["role"] == "me" and x["x"])
    result = load_result(tmp_path / "run")
    assert [(g.start_s, round(g.end_s, 1), g.reason) for g in result.gaps] == [
        (0.0, 6.0, "you said this was not you")
    ]
    assert sum(map(sum, result.heatmap)) == len(result.points) == 60
    assert state.stats.me_tracked_pct == pytest.approx(50)


@pytest.mark.parametrize("when", ["stopped", "finished"])
def test_was_not_me_given_after_the_run_stopped_survives_a_resume(tmp_path, when):
    video = scene(tmp_path, two_players)
    wrong = click(0, 3.05, 9.7)
    config = {"end_s": 8.0} if when == "finished" else {}
    first = Run(
        video,
        tmp_path / "run",
        identity=wrong,
        hook=(lambda n: n == 240 and first.run.stop()) if when == "stopped" else None,
        **config,
    )
    first.finish()
    right = click(6.0, 3.05, 3.0).model_copy(update={"wrong_from": 2.0})
    first.run.set_identity(right)
    kept = [x for x in read_rows(tmp_path / "run") if x["x"] is not None]
    assert max(x["t"] for x in kept) < 2.0
    assert first.run.state.stats.me_tracked_pct < 30
    second = Run(video, tmp_path / "run", identity=None, **config)
    second.finish()
    mine = [x for x in read_rows(tmp_path / "run") if x["role"] == "me"]
    assert all(x["x"] is None for x in mine if 2.0 <= x["t"] < 6.0)
    if when == "stopped":
        assert all(x["y"] == pytest.approx(3.0) for x in mine if x["t"] >= 8.1)


# your shirt, other shorts
TAN = ((225, 225, 225), (133, 156, 205))
MINE = ((225, 225, 225), (205, 133, 156))
RED_TOP = ((40, 40, 210), (25, 25, 25))


def my_x(folder) -> list[tuple[float, float]]:
    return [(r["t"], r["x"]) for r in read_rows(folder) if r["role"] == "me" and r["x"] is not None]


def test_a_same_shirt_bystander_crossing_you_never_gets_your_track(tmp_path):
    def script(n: int):
        # the bystander walks to where you stand, passes, and comes back
        x = 5.5 - 7.0 * abs(((n / 90) % 2) - 1)
        return [A_HOME, B_HOME, (x, 2.6)]

    video = scene(tmp_path, script, outfits=(MINE, RED_TOP, TAN))
    r = Run(video, tmp_path / "run", script=script, identity=CLICK_A, pause_on_end_change=False)
    r.finish()
    rows = my_x(tmp_path / "run")
    assert [t for t, x in rows if abs(x - 2.0) > 0.05] == []
    assert len(rows) > 60  # you are still followed while they are away


def test_a_hidden_torso_costs_nothing_while_you_are_alone(tmp_path):
    video = scene(tmp_path, two_players)
    r = Run(video, tmp_path / "run")
    blind = r.backend.pose

    def pose(image, boxes):
        keypoints, scores = blind(image, boxes)
        if r.backend.shown > 0:
            scores[:, 5] = 0.0  # one shoulder lost from the second sample on
        r.backend.shown += 1
        return keypoints, scores

    r.backend.shown = 0
    r.backend.pose = pose
    r.finish()
    assert len(my_x(tmp_path / "run")) == 120


def test_progress_is_never_reported_before_it_is_on_disk(tmp_path):
    seen = []
    r = Run(
        scene(tmp_path, two_players),
        tmp_path / "run",
        on_frame=lambda frame, jpeg: seen.append(
            (
                frame.stats.processed_frames,
                sum(x["role"] == "me" for x in read_rows(tmp_path / "run")),
            )
        ),
    )
    r.backend.hook = lambda n: n % 30 == 0 and time.sleep(0.05)
    r.finish()
    assert seen and all(on_disk >= reported for reported, on_disk in seen)


def test_a_correction_to_a_saved_run(tmp_path):
    video = scene(tmp_path, two_players)
    r = Run(video, tmp_path / "run")
    state = r.finish()
    folder = tmp_path / "run"
    result = apply_correction(folder, 4.0, 6.0)
    assert [(g.start_s, round(g.end_s, 1)) for g in result.gaps] == [(4.0, 6.1)]
    assert len(result.points) == 99 == sum(map(sum, result.heatmap))
    assert [p.t for p in result.points if p.t > 6.0][0] == pytest.approx(6.1)
    apply_correction(folder, 5.0, 7.0)  # overlapping
    result = apply_correction(folder, 9.0, 9.0)
    assert [(g.start_s, round(g.end_s, 1)) for g in result.gaps] == [(4.0, 7.1), (9.0, 9.1)]
    assert result == load_result(folder) == apply_correction(folder, 9.0, 9.0)
    assert saved_stats(folder, state.stats).me_tracked_pct == pytest.approx(result.tracked_pct)
    result = apply_correction(folder, click(10, 0, 0).model_copy(update={"wrong_from": 10.0}))
    assert max(p.t for p in result.points) < 10.0
    for bad in ((None,), (5.0, 4.0), (-1.0,)):
        with pytest.raises(ValueError):
            apply_correction(folder, *bad)
    with pytest.raises(FileNotFoundError):
        apply_correction(tmp_path / "nothing", 1.0)


@pytest.mark.parametrize("to_the_end", [True, False])
def test_continuing_a_corrected_run_asks_only_if_the_end_was_disowned(tmp_path, to_the_end):
    video = scene(tmp_path, two_players)
    first = Run(video, tmp_path / "run", hook=lambda n: n == 240 and first.run.stop())
    first.finish()
    before = len(load_result(tmp_path / "run").points)
    apply_correction(tmp_path / "run", 2.0, None if to_the_end else 4.0)
    second = Run(video, tmp_path / "run", identity=None)
    second.run.start()
    if to_the_end:
        wait_for(lambda: second.run.state.status == "paused" and second.frames)
        assert second.run.state.message == CORRECTED_REASON
        second.run.set_identity(click(second.frames[-1][0].t, 3.05, 3.0))
        second.run.resume()
    assert second.run.join(30)
    if not to_the_end:
        assert "paused" not in [s.status for s in second.states]
    points = load_result(tmp_path / "run").points
    assert not [p for p in points if 2.0 <= p.t <= 4.0]
    assert max(p.t for p in points) > 11.5
    assert len([p for p in points if p.t < 2.0]) == 20 and before > 70


@pytest.mark.parametrize("hidden", [(), ("thigh", "shin")])
def test_looks_are_compared_relatively_and_hidden_parts_never_match(hidden):
    def paint(shirt, shorts):
        image = np.full((200, 100, 3), (70, 110, 90), np.uint8)
        image[30:104], image[104:] = shirt, shorts
        xy = {5: (30, 40), 6: (70, 40), 11: (35, 100), 12: (65, 100), 13: (35, 140)}
        xy |= {14: (65, 140), 15: (35, 185), 16: (65, 185)}
        points = [(*xy.get(i, (50, 100)), 0.9 if i in xy else 0.0) for i in range(26)]
        return look_of(image, points, np.array([80, 100, 90], np.float32))

    mine, tan = paint(*MINE), paint(*TAN)
    player = Profile()
    player.seed(mine)
    assert player.judge(mine, []) == "yes"
    shown = {part: value for part, value in tan.items() if part not in hidden}
    assert player.judge(shown, [tan]) == ("no" if not hidden else "ambiguous")
    seen = {part: value for part, value in mine.items() if part not in hidden}
    assert player.judge(seen, [tan]) == ("yes" if not hidden else "ambiguous")
    assert player.judge(seen, []) == ("yes" if not hidden else "unclear")
    assert player.judge({}, []) == "unclear"
