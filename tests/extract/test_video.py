import numpy as np
import pytest
from fakes import frame_number, set_mp4_rotation, write_video

from extract.video import frame_at, iter_frames, probe, read_frame, to_bgr

VFR_TIMES = [5.0, 5.033, 5.066, 5.2, 5.233, 5.5, 5.533, 5.6, 6.1, 6.133, 6.2]
VFR = [t + i * 1.2 for i in range(5) for t in VFR_TIMES]


def test_vfr_uses_real_timestamps_from_the_first_frame(tmp_path):
    path = write_video(tmp_path / "vfr.mkv", VFR, size=(64, 48))
    seen = [(t, frame_number(to_bgr(f))) for t, f in iter_frames(path)]
    assert [n for _, n in seen] == list(range(len(VFR)))
    np.testing.assert_allclose([t for t, _ in seen], np.array(VFR) - VFR[0], atol=1e-3)
    info = probe(path)
    assert info.is_vfr
    assert info.duration_s == pytest.approx(VFR[-1] - VFR[0], abs=0.05)


def test_constant_rate_and_seeking(tmp_path):
    path = write_video(tmp_path / "cfr.mp4", [i / 30 for i in range(240)], codec="libx264")
    info = probe(path)
    assert not info.is_vfr and info.codec == "h264" and not info.is_demo
    assert info.avg_fps == pytest.approx(30, abs=0.1)
    for wanted, expected in ((0.0, 0.0), (3.01, 91 / 30), (6.0, 6.0), (99.0, 239 / 30)):
        _, actual = frame_at(path, wanted)
        assert actual == pytest.approx(expected, abs=2e-3)
    jpeg, actual = read_frame(path, 1.0)
    assert jpeg[:2] == b"\xff\xd8" and actual == pytest.approx(1.0, abs=2e-3)


@pytest.mark.parametrize("fmt", ["cfr.mkv", "vfr.mkv"])
def test_seek_returns_the_right_frame(tmp_path, fmt):
    # MKV stores whole milliseconds, so those are the real timestamps
    times = VFR if fmt.startswith("vfr") else [round(i / 30, 3) for i in range(len(VFR))]
    path = write_video(tmp_path / fmt, times, size=(64, 48))
    for i in (0, 7, 23, len(times) - 1):
        image, _ = frame_at(path, times[i] - times[0])
        assert frame_number(image) == i


@pytest.mark.parametrize(
    ("rotation", "marker"),
    [(90, "top_right"), (180, "bottom_right"), (270, "bottom_left")],
)
def test_rotation_metadata_is_applied(tmp_path, rotation, marker):
    path = write_video(tmp_path / "r.mp4", [0, 0.033, 0.066], size=(160, 96), codec="libx264")
    set_mp4_rotation(path, rotation)
    info = probe(path)
    assert info.rotation == rotation
    assert (info.width, info.height) == ((96, 160) if rotation % 180 else (160, 96))
    image, _ = frame_at(path, 0)
    assert image.shape[:2] == (info.height, info.width)
    corners = {
        "top_left": image[5, 5],
        "top_right": image[5, -5],
        "bottom_left": image[-5, 5],
        "bottom_right": image[-5, -5],
    }
    assert {name for name, value in corners.items() if value.mean() > 150} == {marker}


def test_missing_file():
    with pytest.raises(FileNotFoundError):
        probe("no/such/video.mp4")
