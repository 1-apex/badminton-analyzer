import numpy as np
import pytest
from fakes import CALIB_IDS, HEIGHT, WIDTH, clicks_for, pixel

from extract import demo
from extract.geometry import (
    CAMERA_DOUBT,
    COURT_POINTS,
    apply_homography,
    calibrate,
    court_points,
    projected_lines,
)
from schemas.live import CalibrationPoint, RunConfig


def errors_on_all_court_points(result) -> np.ndarray:
    pixels = np.array([pixel(p.x, p.y) for p in COURT_POINTS])
    court, _ = apply_homography(np.array(result.homography), pixels)
    return np.linalg.norm(court - [[p.x, p.y] for p in COURT_POINTS], axis=1)


def test_court_points_are_unique_and_explained():
    points = court_points()
    assert len({p.id for p in points}) == len(points) == 22
    assert {(p.x, p.y) for p in points} >= {(0, 0), (6.1, 13.4), (0.46, 4.72), (3.05, 8.68)}
    assert all("outer edge" in p.instruction or p.id.startswith("net_") for p in points)


@pytest.mark.parametrize("ids", [CALIB_IDS[:4], CALIB_IDS])
def test_exact_recovery(ids):
    result = calibrate(clicks_for(ids), WIDTH, HEIGHT)
    assert result.ok
    assert errors_on_all_court_points(result).max() < 1e-6
    assert result.rms_error_m < 1e-6
    assert (result.held_out_error_m is None) == (len(ids) == 4)
    assert {line.name for line in result.lines} >= {"near_baseline", "net", "far_centre_line"}


def test_noisy_clicks():
    rng = np.random.default_rng(3)
    clicks = [
        CalibrationPoint(
            point_id=c.point_id, px=c.px + rng.normal(0, 0.7), py=c.py + rng.normal(0, 0.7)
        )
        for c in clicks_for(CALIB_IDS)
    ]
    result = calibrate(clicks, WIDTH, HEIGHT)
    assert result.ok
    assert 0 < result.rms_error_m < 0.1
    assert result.held_out_error_m > result.rms_error_m
    assert errors_on_all_court_points(result).max() < 0.2


def assert_rejected(clicks, word: str):
    result = calibrate(clicks, WIDTH, HEIGHT)
    assert not result.ok and result.homography is None
    assert word in result.warnings[0]


def test_bad_inputs_are_rejected_with_a_reason():
    good = clicks_for(CALIB_IDS)
    assert_rejected(good[:3], "At least 4")
    assert_rejected(good[:3] + good[:1], "twice")
    assert_rejected(good[:3] + [good[0].model_copy(update={"point_id": "net_left"})], "same spot")
    assert_rejected(good[:3] + [good[3].model_copy(update={"point_id": "nope"})], "Unknown")
    assert_rejected(
        clicks_for(
            [
                "near_left_corner",
                "near_right_corner",
                "near_left_singles_baseline",
                "near_centre_baseline",
                "far_left_corner",
            ]
        ),
        "line",
    )
    mirrored = [c.model_copy(update={"px": WIDTH - c.px}) for c in good]
    assert_rejected(mirrored, "mirrored")
    turned = [c.model_copy(update={"px": WIDTH - c.px, "py": HEIGHT - c.py}) for c in good]
    assert_rejected(turned, "near and far")
    misclick = good[:-1] + [good[-1].model_copy(update={"px": good[-1].px - 150})]
    assert not calibrate(misclick, WIDTH, HEIGHT).ok


def test_lines_behind_the_camera_are_dropped():
    camera = demo.CAMERA.copy()
    demo_camera = demo.CAMERA
    try:
        demo.CAMERA = camera + [0, 9.0, 0]  # now standing 4 m inside the court
        demo.LOOK_AT = demo.LOOK_AT + [0, 9.0, 0]
        matrix = demo.court_to_pixel(demo.camera_matrix())
    finally:
        demo.CAMERA = demo_camera
        demo.LOOK_AT = demo.LOOK_AT - [0, 9.0, 0]
    names = {line.name for line in projected_lines(matrix, 1280, 720)}
    assert "far_baseline" in names and "near_baseline" not in names


@pytest.mark.parametrize(
    "bad", [{"sample_fps": 0}, {"start_s": 5, "end_s": 5}, {"start_s": -1}, {"model": "huge"}]
)
def test_run_config_validation(bad):
    with pytest.raises(ValueError):
        RunConfig(**bad)


@pytest.mark.parametrize("wrong", ["near_right_singles_short", "net_right", "near_centre_short"])
def test_a_wrong_intersection_among_four_points_is_doubted(wrong):
    ids = CALIB_IDS[:4]
    good = clicks_for(ids)
    assert CAMERA_DOUBT not in calibrate(good, WIDTH, HEIGHT).warnings
    other = clicks_for([wrong])[0]
    swapped = [good[0], other.model_copy(update={"point_id": ids[1]}), *good[2:]]
    result = calibrate(swapped, WIDTH, HEIGHT)
    assert not result.ok or CAMERA_DOUBT in result.warnings
