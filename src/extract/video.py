"""Streaming video access with PyAV: probing, rotation, real PTS and seeking.

``t`` is a frame's PTS minus the PTS of the first frame, in seconds. ``rotation`` is the
clockwise turn in degrees (0, 90, 180, 270) needed to show the stored picture upright; every
pixel coordinate in this project refers to the frame after that turn.
"""

import hashlib
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path

import av
import cv2
import numpy as np

from schemas.live import VideoInfo

JPEG_QUALITY = 75
_VFR_WINDOW = 400
_EPS = 1e-4


def display_rotation(frame: av.VideoFrame) -> int:
    """Clockwise degrees to turn a decoded frame upright.

    PyAV's ``VideoFrame.rotation`` is FFmpeg's display-matrix angle, counter-clockwise.
    """
    return int(round(-(frame.rotation or 0) / 90.0)) % 4 * 90


def to_bgr(frame: av.VideoFrame) -> np.ndarray:
    """Upright BGR image of a decoded frame."""
    image = frame.to_ndarray(format="bgr24")
    turns = display_rotation(frame) // 90
    if turns:
        image = np.ascontiguousarray(np.rot90(image, k=-turns))
    return image


def encode_jpeg(image: np.ndarray, max_width: int | None = None) -> bytes:
    if max_width and image.shape[1] > max_width:
        height = round(image.shape[0] * max_width / image.shape[1])
        image = cv2.resize(image, (max_width, height), interpolation=cv2.INTER_AREA)
    ok, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    if not ok:
        raise RuntimeError("JPEG encoding failed")
    return data.tobytes()


def _open(path: str) -> av.container.InputContainer:
    container = av.open(path)
    if not container.streams.video:
        container.close()
        raise ValueError(f"No video stream in {path}")
    container.streams.video[0].thread_type = "AUTO"
    return container


@lru_cache(maxsize=32)
def _first_pts(path: str, mtime_ns: int) -> int:
    with _open(path) as container:
        for frame in container.decode(video=0):
            if frame.pts is not None:
                return frame.pts
    raise ValueError(f"No decodable frame with a timestamp in {path}")


def first_pts(path: str | Path) -> int:
    path = str(path)
    return _first_pts(path, Path(path).stat().st_mtime_ns)


def iter_frames(path: str | Path, start_s: float = 0.0) -> Iterator[tuple[float, av.VideoFrame]]:
    """Yield ``(t, frame)`` in order, from the first frame with ``t >= start_s``."""
    path = str(path)
    origin = first_pts(path)
    with _open(path) as container:
        stream = container.streams.video[0]
        time_base = float(stream.time_base)
        back = 0.0
        while True:
            if start_s > 0:
                # A seek can land after the target (B-frames, sparse keyframes), so
                # check the first decoded frame and back off further if it did.
                target = origin + int(max(0.0, start_s - back) / time_base)
                container.seek(target, stream=stream, backward=True)
            frames = (f for f in container.decode(stream) if f.pts is not None)
            first = next(frames, None)
            overshot = first is None or (first.pts - origin) * time_base > start_s + _EPS
            if start_s > 0 and overshot and back < start_s:
                back = max(2.0, back * 4)
                continue
            break
        if first is None:
            return
        frame = first
        while frame is not None:
            t = (frame.pts - origin) * time_base
            if t >= start_s - _EPS:
                yield t, frame
            frame = next(frames, None)


def frame_at(path: str | Path, t: float) -> tuple[np.ndarray, float]:
    """The first frame at or after ``t`` (upright BGR), or the last frame if ``t`` is later."""
    for actual, frame in iter_frames(path, max(0.0, t)):
        return to_bgr(frame), actual
    back = 1.0
    while True:
        start = max(0.0, t - back)
        last = None
        for actual, frame in iter_frames(path, start):
            last = (actual, frame)
        if last is not None:
            return to_bgr(last[1]), last[0]
        if start == 0:
            raise ValueError(f"No decodable frames in {path}")
        back *= 4


def read_frame(path: str | Path, t: float) -> tuple[bytes, float]:
    image, actual = frame_at(path, t)
    return encode_jpeg(image), actual


def _steps(container: av.container.InputContainer, stream, offset: int | None) -> list[int]:
    """PTS differences over a window of packets, without decoding."""
    if offset is not None:
        container.seek(offset, stream=stream, backward=True)
    stamps = []
    for packet in container.demux(stream):
        if packet.pts is not None:
            stamps.append(packet.pts)
        if len(stamps) >= _VFR_WINDOW:
            break
    stamps.sort()
    # packets arrive in decode order, so the edges of a window can have false holes
    return [b - a for a, b in zip(stamps, stamps[1:], strict=False)][8:-8]


def _duration_from_packets(container, stream, first: int) -> float:
    """For files whose stream has no duration (MKV): read the last few packets."""
    time_base = float(stream.time_base)
    nominal = (container.duration or 0) / av.time_base
    offset = first + int(max(0.0, nominal - 2 * first * time_base - 10) / time_base)
    container.seek(offset, stream=stream, backward=True)
    ends = [p.pts + (p.duration or 0) for p in container.demux(stream) if p.pts is not None]
    return max(0.0, (max(ends, default=first) - first) * time_base)


def video_id(path: Path) -> str:
    key = f"{path}|{path.stat().st_size}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def probe(path: str | Path) -> VideoInfo:
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"No such video: {path}")
    with _open(str(path)) as container:
        stream = container.streams.video[0]
        codec = stream.codec_context.name
        time_base = float(stream.time_base)
        first = next((f for f in container.decode(stream) if f.pts is not None), None)
        if first is None:
            raise ValueError(f"No decodable frame with a timestamp in {path}")
        rotation = display_rotation(first)
        width, height = first.width, first.height
        if rotation in (90, 270):
            width, height = height, width
        if stream.duration:
            end = (stream.start_time or 0) + stream.duration
            duration = max(0.0, (end - first.pts) * time_base)
        else:
            duration = _duration_from_packets(container, stream, first.pts)
        offsets: list[int | None] = [None]
        if duration > 120:
            offsets += [first.pts + int(duration * f / time_base) for f in (0.33, 0.66, 0.9)]
        container.seek(first.pts, stream=stream, backward=True)
        steps = [s for offset in offsets for s in _steps(container, stream, offset)]
        avg_fps = float(stream.average_rate or 0)
    is_vfr = False
    if steps:
        typical = float(np.median(steps))
        is_vfr = bool(np.mean(np.abs(np.array(steps) - typical) > 0.2 * typical) > 0.005)
    return VideoInfo(
        id=video_id(path),
        name=path.name,
        path=str(path),
        width=width,
        height=height,
        duration_s=duration,
        codec=codec,
        avg_fps=avg_fps,
        is_vfr=is_vfr,
        rotation=rotation,
        is_demo=(path.parent / "truth.json").is_file() and path.stem == "demo",
    )
