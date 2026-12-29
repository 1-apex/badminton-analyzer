import numpy as np
import pytest

from extract.motion import Odometer
from extract.tracking import AirborneDetector, Candidate, SideTracker, foot_point, match_click


def walk(points, hz=10):
    odometer = Odometer()
    for i, xy in enumerate(points):
        odometer.add(i / hz, None if xy is None else tuple(xy))
    return odometer


def test_standing_still_adds_almost_nothing():
    noise = np.random.default_rng(0).normal(0, 0.04, (600, 2))
    raw = np.linalg.norm(np.diff(noise, axis=0), axis=1).sum()
    odometer = walk(noise + [3, 3])
    assert raw > 30  # what a naive sum would report
    assert odometer.distance_m < 0.5  # over one minute
    assert odometer.speed_mps < 0.4


@pytest.mark.parametrize("peak", [1.0, 3.0, 5.0])
def test_known_path_within_ten_percent(peak):
    rng = np.random.default_rng(1)
    # out 5 m and back, speeding up and slowing down like a person, at 10 samples a second
    leg_s = np.pi * 2.5 / peak
    t = np.arange(0, 2 * leg_s, 0.1)
    d = 2.5 * (1 - np.cos(np.pi * t / leg_s))
    path = np.c_[np.full(len(d), 2.0), 1 + d] + rng.normal(0, 0.02, (len(d), 2))
    assert walk(path).distance_m == pytest.approx(10, rel=0.1)


def test_jumps_and_gaps_add_nothing():
    teleport = [(1, 1)] * 20 + [(5, 9)] * 20
    assert walk(teleport).distance_m == 0
    spike = [(1, 1)] * 20 + [(5, 9)] + [(1, 1)] * 20
    assert walk(spike).distance_m == 0
    moved_during_gap = [(1, 1)] * 20 + [None] * 5 + [(2, 2)] * 20
    assert walk(moved_during_gap).distance_m == 0


def test_jump_is_flagged_and_walking_away_is_not():
    detector = AirborneDetector()
    lift = [0, 0, 0, 30, 45, 45, 30, 0, 0]
    flags = [detector.update(i / 10, 500 - up, 200) for i, up in enumerate(lift)]
    assert flags[3:7] == [True] * 4
    assert not any(flags[:3]) and not any(flags[7:])
    detector = AirborneDetector()
    assert not any(detector.update(i / 10, 500 - 10 * i, 200) for i in range(30))


def test_jump_while_moving_away_ends_at_landing():
    detector = AirborneDetector()
    lift = [0, 0, 0, 30, 45, 45, 30, 0, 0, 0, 0, 0]
    flags = [detector.update(i / 10, 500 - 8 * i - up, 200) for i, up in enumerate(lift)]
    assert flags[3:6] == [True] * 3
    assert not any(flags[8:])


def test_side_tracker_marks_ambiguity():
    tracker = SideTracker("your")
    two = [Candidate(0, (1.0, 2.0)), Candidate(1, (5.0, 2.0))]
    assert tracker.select(0.0, two).candidate is None
    assert tracker.select(0.1, []).reason == "no one seen on your side"
    tracker.seed(0.2, (1.1, 2.0))
    assert tracker.select(0.3, two).candidate.index == 0
    close = [Candidate(0, (1.0, 2.0)), Candidate(1, (1.5, 2.0))]
    assert tracker.select(0.4, close).candidate is None
    assert "jumped" in tracker.select(0.5, [Candidate(0, (6.0, 6.0))]).reason


def seen(verdict, x=1.0, y=2.0):
    return [Candidate(0, (x, y), verdict)]


def test_after_a_break_only_a_clear_match_picks_you_up_again():
    tracker = SideTracker("your")
    tracker.seed(0.0, (1.0, 2.0))
    for t, verdict in ((1.0, "unclear"), (1.1, "maybe"), (1.2, "ambiguous"), (1.3, "no")):
        assert tracker.select(t, seen(verdict)).candidate is None
    assert tracker.select(1.4, seen("yes")).candidate is not None
    # far from where you were: the clothing has to say so twice running
    assert tracker.select(2.5, seen("yes", x=6.0)).candidate is None
    assert tracker.select(2.6, seen("yes", x=6.0)).candidate is not None


@pytest.mark.parametrize("verdict", ["unclear", "maybe", "ambiguous"])
def test_alone_and_unbroken_position_is_enough(verdict):
    tracker = SideTracker("your")
    tracker.seed(0.0, (1.0, 2.0))
    choices = [tracker.select(i / 10, seen(verdict)) for i in range(1, 100)]
    assert all(c.candidate and c.tentative for c in choices)


def test_once_someone_came_near_only_a_clear_match_will_do():
    def crowded(xy, skip):
        return True

    tracker = SideTracker("your")
    tracker.seed(0.0, (1.0, 2.0))
    assert tracker.select(0.1, seen("unclear"), crowded).candidate is None
    assert tracker.select(0.2, seen("unclear")).candidate is None
    assert tracker.select(0.3, seen("yes")).candidate is not None  # clear, and alone again
    assert tracker.select(0.4, seen("unclear")).candidate is not None


def test_someone_seen_beside_you_is_not_taken_for_you_by_position():
    me, other = Candidate(0, (1.0, 2.0), "yes"), Candidate(1, (2.6, 2.0), "ambiguous")
    tracker = SideTracker("your")
    tracker.seed(0.0, me.xy)
    assert tracker.select(0.1, [me, other]).candidate is me
    for i in range(2, 8):  # you are not detected; they are
        assert tracker.select(i / 10, [other]).candidate is None


def test_click_must_point_at_someone():
    boxes = [np.array([100, 100, 140, 200]), np.array([300, 80, 320, 130])]
    courts = [(3.0, 3.0), (3.0, 10.0)]
    assert match_click(120, 150, boxes, courts) == 0
    assert match_click(310, 100, boxes, courts) == 1
    assert match_click(600, 100, boxes, courts) is None
    assert match_click(120, 150, boxes, [(12.0, 3.0), (3.0, 10.0)]) is None


def test_feet_then_ankles_then_nothing():
    p2c = np.diag([0.01, 0.01, 1.0])
    keypoints = np.full((26, 2), 50.0)
    keypoints[[15, 16]] = [200, 280]
    keypoints[[20, 21, 22, 23]] = [200, 310]
    keypoints[[24, 25]] = [200, 290]
    scores = np.full(26, 0.9)
    assert foot_point(keypoints, scores, p2c, 640, 480)[1] == pytest.approx((2.0, 3.0))
    scores[20:] = 0.1
    assert foot_point(keypoints, scores, p2c, 640, 480)[1] == pytest.approx((2.0, 2.8))
    scores[:] = 0.1
    assert foot_point(keypoints, scores, p2c, 640, 480) == (None, None)
    scores[:] = 0.9
    assert foot_point(keypoints, scores, p2c, 640, 250) == (None, None)  # feet out of frame
