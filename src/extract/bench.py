"""Short timing of every model and backend on the demo: ``python -m extract.bench``.

Each combination runs the real engine on a few seconds of the demo video. Times are medians
after the first 5 samples. Demo frames are 720p H.264; a phone's 1080p or HEVC video costs
more to decode, which ``--decode-probe`` measures separately.
"""

import argparse
import shutil
import tempfile
import time
from fractions import Fraction
from pathlib import Path

import av
import numpy as np

from extract.engine import LiveRun, calibrate, probe
from extract.evaluate import clicks_and_calibration
from extract.pose import CONCRETE_BACKENDS
from extract.video import iter_frames, to_bgr
from schemas.live import RunConfig

MATCH_S = 45 * 60
SAMPLE_FPS = 10


def measure(video, calibration, click, model: str, backend: str, seconds: float) -> None:
    frames, out_dir = [], Path(tempfile.mkdtemp(prefix="bench-"))
    run = LiveRun(
        "bench",
        video,
        calibration,
        RunConfig(model=model, backend=backend, end_s=seconds, sample_fps=SAMPLE_FPS),
        click,
        out_dir,
        lambda frame, jpeg: frames.append(frame.stats),
        lambda state: None,
    )
    run.start()
    run.join()
    state = run.state
    shutil.rmtree(out_dir, ignore_errors=True)
    if state.status != "done":
        print(f"{model:9s} {backend:13s} FAILED: {state.error}")
        return
    steady = frames[5:]
    decode, detect, pose = (
        float(np.median([getattr(s, key) for s in steady]))
        for key in ("decode_ms", "detect_ms", "pose_ms")
    )
    fps = state.stats.process_fps
    hours = MATCH_S * SAMPLE_FPS / fps / 3600
    print(
        f"{model:9s} {backend:13s} decode {decode:6.1f} ms  detect {detect:7.1f} ms  "
        f"pose {pose:6.1f} ms  total {fps:5.2f} samples/s  45 min match: {hours:5.2f} h"
    )


def decode_probe() -> None:
    """Decode cost of a synthetic 1080p30 clip per sample at 10 samples a second."""
    source = [to_bgr(f) for t, f in iter_frames("data/demo/demo.mp4") if t < 4]
    with tempfile.TemporaryDirectory() as folder:
        for codec in ("libx264", "libx265"):
            path = Path(folder) / f"{codec}.mp4"
            with av.open(str(path), "w") as container:
                stream = container.add_stream(codec, rate=Fraction(30, 1))
                stream.width, stream.height, stream.pix_fmt = 1920, 1080, "yuv420p"
                stream.options = {"preset": "veryfast", "crf": "23"}
                for image in source:
                    frame = av.VideoFrame.from_ndarray(image, format="bgr24")
                    container.mux(stream.encode(frame.reformat(1920, 1080)))
                container.mux(stream.encode())
            started, count = time.perf_counter(), 0
            for _, frame in iter_frames(path):
                if count % 3 == 0:
                    to_bgr(frame)
                count += 1
            each = (time.perf_counter() - started) * 1000 / (count / 3)
            print(f"decode 1080p30 {codec}: {each:.1f} ms per sample at 10 samples/s")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo-dir", type=Path, default=Path("data/demo"))
    parser.add_argument("--seconds", type=float, default=4.0)
    parser.add_argument("--decode-probe", action="store_true")
    args = parser.parse_args()
    video = probe(args.demo_dir / "demo.mp4")
    _, points, clicks = clicks_and_calibration(args.demo_dir)
    calibration = calibrate(points, video.width, video.height)
    for model in ("fast", "balanced"):
        for backend in CONCRETE_BACKENDS:
            measure(video, calibration, clicks[0], model, backend, args.seconds)
    if args.decode_probe:
        decode_probe()


if __name__ == "__main__":
    main()
