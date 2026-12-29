"""Test helpers: a synthetic camera, numbered-frame videos and a scripted pose backend."""

import struct
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np

from extract import demo
from extract.geometry import COURT_POINTS, NET_Y, calibrate
from extract.tracking import crop_region
from schemas.live import CalibrationPoint, CalibrationResult

WIDTH, HEIGHT = 640, 360
P = np.diag([0.5, 0.5, 1.0]) @ demo.camera_matrix()
CALIB_IDS = [
    "near_left_corner",
    "near_right_corner",
    "far_left_corner",
    "far_right_corner",
    "near_centre_short",
    "far_centre_short",
    "net_left",
    "net_right",
]


def pixel(x: float, y: float) -> np.ndarray:
    return demo.project(P, x, y)


def clicks_for(ids: list[str]) -> list[CalibrationPoint]:
    court = {p.id: (p.x, p.y) for p in COURT_POINTS}
    out = []
    for i in ids:
        u, v = pixel(*court[i])
        out.append(CalibrationPoint(point_id=i, px=float(u), py=float(v)))
    return out


def calibration() -> CalibrationResult:
    return calibrate(clicks_for(CALIB_IDS), WIDTH, HEIGHT)


def write_video(
    path: Path,
    times: list[float],
    size: tuple[int, int] = (WIDTH, HEIGHT),
    codec: str = "ffv1",
    paint: Callable[[int], np.ndarray] | None = None,
) -> Path:
    """One frame per entry of ``times`` (seconds); frame ``i`` is filled with the number i,
    or is whatever ``paint(i)`` draws."""
    with av.open(str(path), "w") as container:
        stream = container.add_stream(codec, rate=30)
        stream.width, stream.height = size
        stream.pix_fmt = "bgr0" if codec == "ffv1" else "yuv420p"
        stream.codec_context.time_base = Fraction(1, 1000)
        for i, t in enumerate(times):
            image = np.zeros((size[1], size[0], 3), np.uint8)
            image[..., 0], image[..., 1] = i % 256, i // 256
            if paint:
                image = paint(i)
            elif codec != "ffv1":
                image[:] = 40
                image[: size[1] // 4, : size[0] // 4] = 230  # marker: stored top-left
            frame = av.VideoFrame.from_ndarray(image, format="bgr24")
            frame.pts, frame.time_base = round(t * 1000), Fraction(1, 1000)
            container.mux(stream.encode(frame))
        container.mux(stream.encode())
    return path


def set_mp4_rotation(path: Path, clockwise: int) -> None:
    """Write the display matrix into the MP4 track header, as phones do."""
    one = 0x10000
    a, b, c, d = {90: (0, one, -one, 0), 180: (-one, 0, 0, -one), 270: (0, -one, one, 0)}[clockwise]
    data = bytearray(path.read_bytes())
    at = data.index(b"tkhd") + 4
    assert data[at] == 0, "expected a version 0 tkhd box"
    matrix = at + 40
    data[matrix : matrix + 36] = struct.pack(">9i", a, b, 0, c, d, 0, 0, 0, 0x40000000)
    path.write_bytes(bytes(data))


def frame_number(image: np.ndarray) -> int:
    return int(image[0, 0, 0]) + 256 * int(image[0, 0, 1])


Script = Callable[[int], list[tuple[float, float]]]


def person_box(x: float, y: float) -> np.ndarray:
    u, v = pixel(x, y)
    h = 1.7 * float(np.linalg.norm(demo.project(P, x, y, 1.0) - pixel(x, y)))
    return np.array([u - 0.2 * h, v - h, u + 0.2 * h, v])


Outfit = tuple[tuple[int, int, int], tuple[int, int, int]]  # shirt and shorts, BGR


def painter(
    script: Script, outfits: list[Outfit], light: Callable[[int], float] = lambda i: 1.0
) -> Callable[[int], np.ndarray]:
    """Frames with the scripted people dressed in ``outfits`` on a plain floor. The frame
    number is written in a small block where the engine's crop of the frame begins."""
    x0, y0 = crop_region(np.array(calibration().homography), WIDTH, HEIGHT)[:2]

    def paint(i: int) -> np.ndarray:
        image = np.full((HEIGHT, WIDTH, 3), (70, 110, 90), np.uint8)
        people = list(zip(script(i), outfits, strict=False))
        for (x, y), (shirt, shorts) in sorted(people, key=lambda p: -p[0][1]):
            x1, top, x2, bottom = person_box(x, y)
            h = bottom - top
            for low, high, colour in ((0.15, 0.52, shirt), (0.52, 1.0, shorts)):
                corner = (int(x1), int(top + low * h))
                cv2.rectangle(image, corner, (int(x2), int(top + high * h)), colour, -1)
        image = np.clip(image * light(i), 0, 255).astype(np.uint8)
        image[y0 : y0 + 2, x0 : x0 + 2] = (i % 256, i // 256, 0)
        return image

    return paint


class FakeBackend:
    """Puts upright stick people at scripted court positions, per frame number."""

    name = "fake"

    def __init__(self, script: Script, on_frame: Callable[[int], None] | None = None) -> None:
        self.script, self.hook = script, on_frame
        self.crop = crop_region(np.array(calibration().homography), WIDTH, HEIGHT)
        self.feet: list[np.ndarray] = []

    def factory(self, model, backend, sample, notify):
        notify("fake models ready")
        return self

    def detect(self, image: np.ndarray) -> np.ndarray:
        n = frame_number(image)
        if self.hook:
            self.hook(n)
        boxes = [person_box(x, y) - [*self.crop[:2], *self.crop[:2]] for x, y in self.script(n)]
        return np.array(boxes, dtype=float).reshape(-1, 4)

    def pose(self, image, boxes):
        keypoints = np.zeros((len(boxes), 26, 2))
        for i, (x1, y1, x2, y2) in enumerate(boxes):
            cx, w, h = (x1 + x2) / 2, x2 - x1, y2 - y1
            keypoints[i, :] = [cx, (y1 + y2) / 2]
            # shoulders, hips, knees and ankles of an upright person
            for pair, spread, down in (
                ((5, 6), 0.3, 0.2),
                ((11, 12), 0.2, 0.5),
                ((13, 14), 0.2, 0.72),
                ((15, 16), 0.2, 0.93),
            ):
                keypoints[i, pair[0]] = [cx - spread * w, y1 + down * h]
                keypoints[i, pair[1]] = [cx + spread * w, y1 + down * h]
            # both heels and all toes exactly on the floor point
            keypoints[i, [20, 21, 22, 23, 24, 25]] = [cx, y2]
        return keypoints, np.full((len(boxes), 26), 0.9)


def two_players(n: int) -> list[tuple[float, float]]:
    """Near and far player standing still, plus a neighbour off this court."""
    return [(3.05, 3.0), (3.05, NET_Y + 3.0), (8.7, 8.0)]
