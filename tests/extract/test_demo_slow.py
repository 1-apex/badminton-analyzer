"""Real models on a few seconds of the demo video."""

import shutil
from pathlib import Path

import numpy as np
import pytest

from extract import demo
from extract.engine import LiveRun, calibrate, load_result, probe
from extract.evaluate import clicks_and_calibration
from schemas.live import RunConfig

ASSETS = Path(__file__).parents[2] / "data" / "demo" / "assets"


@pytest.mark.slow
def test_real_models_on_the_demo(tmp_path):
    if ASSETS.is_dir():
        shutil.copytree(ASSETS, tmp_path / "assets")
    path = demo.generate(tmp_path, duration_s=4.0)
    video = probe(path)
    assert video.is_demo
    truth, points, clicks = clicks_and_calibration(tmp_path)
    calibration = calibrate(points, video.width, video.height)
    states = []
    run = LiveRun(
        "slow",
        video,
        calibration,
        RunConfig(backend="onnxruntime"),
        clicks[:1],
        tmp_path / "run",
        lambda frame, jpeg: None,
        states.append,
    )
    run.start()
    assert run.join(600)
    assert run.state.status == "done", run.state.error
    result = load_result(tmp_path / "run")
    assert result.tracked_pct > 90
    errors = []
    for point in result.points:
        frame = truth["frames"][round(point.t * truth["fps"])]
        real, other = frame["me"], frame["opponent"]
        errors.append(np.hypot(point.x - real["x"], point.y - real["y"]))
        # every single sample is the owner, not just the median of them
        assert errors[-1] < 1.0
        assert errors[-1] < np.hypot(point.x - other["x"], point.y - other["y"])
    assert np.median(errors) < 0.3
