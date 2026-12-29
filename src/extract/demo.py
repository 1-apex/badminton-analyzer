"""Synthetic demo match with known truth: ``uv run python -m extract.demo``.

Writes ``data/demo/demo.mp4`` (40 s, 1280x720, 30 fps) and ``data/demo/truth.json``: a drawn
court seen from behind and above the near baseline, with two players and one person on a
neighbouring court. It is synthetic: cutouts slide over a drawn floor with no motion blur,
lens distortion or leg movement, so accuracy on it is an optimistic bound for real footage.

People are cutouts of two freely licensed photos, downloaded once into ``data/demo/assets``:

* clown: "Clown-Cutout.png", Wikimedia Commons, CC0 1.0
  https://commons.wikimedia.org/wiki/File:Clown-Cutout.png
* walker: "businesswoman walking isolated", Flickr photo 17123936239, Public Domain Mark
  (found through Openverse) https://live.staticflickr.com/8765/17123936239_c76d7ede68_b.jpg

The floor contact point of each cutout (midway between its two feet) was read off the source
photo by hand; it is what truth positions refer to, to within a few centimetres.
"""

import hashlib
import json
import urllib.request
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np

from extract import geometry as g

WIDTH, HEIGHT, FPS, DURATION_S = 1280, 720, 30, 40.0
FOCAL = 900.0
CAMERA = np.array([g.CENTRE_X, -5.0, 3.6])
LOOK_AT = np.array([g.CENTRE_X, 5.0, 0.2])
NOISE_SIGMA = 3.0
LINE = 0.04
END_CHANGE = (31.0, 36.0)
STILL = (10.0, 18.0)
JUMPS = {"me": [9.0, 21.0, 29.0], "opponent": [16.0]}
JUMP_S, JUMP_M = 0.5, 0.4

ASSETS = {
    "clown": {
        "file": "clown.png",
        "url": "https://commons.wikimedia.org/wiki/Special:FilePath/Clown-Cutout.png",
        "sha256": "b6b46b1a05f8e8ba25fb6946865613489c592bab4dc62f7d9e9706cbb27b9797",
        "contact": (506.0, 2928.0),
        "top": 20.0,
        "bottom": 3050.0,
        "height_m": 1.85,
    },
    "walker": {
        "file": "walker.jpg",
        "url": "https://live.staticflickr.com/8765/17123936239_c76d7ede68_b.jpg",
        "sha256": "020f33faea95670f6a2815f0cfd07ec726c188f27d71a32e3857f3870be4d42d",
        "contact": (311.0, 930.0),
        "top": 57.0,
        "bottom": 992.0,
        "height_m": 1.72,
    },
}

WAYPOINTS = {
    # (time, x, y); the player moves smoothly between consecutive entries
    "me": [
        (0, 3.05, 3.0),
        (2, 3.05, 3.0),
        (4, 1.0, 4.4),
        (6, 3.05, 3.0),
        (8, 5.2, 0.7),
        (10, 3.05, 3.0),
        (18, 3.05, 3.0),
        (20, 0.9, 0.7),
        (22, 3.05, 3.0),
        (24, 5.1, 4.4),
        (26, 3.05, 3.0),
        (28, 4.8, 1.0),
        (30, 3.05, 3.0),
        (31, 3.05, 3.0),
        (33.5, -0.6, 6.7),
        (36, 3.05, 10.4),
        (36.5, 3.05, 10.4),
        (38, 1.2, 12.3),
        (40, 3.05, 10.4),
    ],
    "opponent": [
        (0, 3.05, 10.4),
        (3, 1.1, 12.4),
        (5, 3.05, 10.4),
        (7, 5.0, 9.0),
        (9, 3.05, 10.4),
        (12, 5.1, 12.5),
        (14, 3.05, 10.4),
        (17, 1.0, 9.0),
        (19, 3.05, 10.4),
        (22, 5.2, 12.0),
        (25, 1.3, 11.8),
        (28, 3.05, 9.2),
        (31, 3.05, 10.4),
        (33.5, 6.7, 6.7),
        (36, 3.05, 3.0),
        (38, 4.8, 1.2),
        (40, 3.05, 3.0),
    ],
    "neighbour": [(0, 8.7, 5.0), (12, 8.5, 8.0), (20, 8.5, 8.0), (33, 9.0, 4.0), (40, 8.8, 6.0)],
}
LOOKS = {"me": ("walker", False), "opponent": ("clown", False), "neighbour": ("clown", True)}


def position(name: str, t: float) -> tuple[float, float]:
    points = WAYPOINTS[name]
    for (t0, x0, y0), (t1, x1, y1) in zip(points, points[1:], strict=False):
        if t <= t1:
            s = min(max((t - t0) / (t1 - t0), 0.0), 1.0)
            s = 0.5 * s + 0.5 * s * s * (3 - 2 * s)  # ease in and out, peak 1.25x the mean
            return x0 + (x1 - x0) * s, y0 + (y1 - y0) * s
    return points[-1][1], points[-1][2]


def lift(name: str, t: float) -> float:
    for start in JUMPS.get(name, []):
        s = (t - start) / JUMP_S
        if 0 < s < 1:
            return JUMP_M * 4 * s * (1 - s)
    return 0.0


def camera_matrix() -> np.ndarray:
    """3x4 projection from court metres (z up) to pixels."""
    forward = LOOK_AT - CAMERA
    forward = forward / np.linalg.norm(forward)
    right = np.cross(forward, [0.0, 0.0, 1.0])
    right /= np.linalg.norm(right)
    down = np.cross(forward, right)
    rotation = np.vstack([right, down, forward])
    intrinsic = np.array([[FOCAL, 0, WIDTH / 2], [0, FOCAL, HEIGHT / 2], [0, 0, 1]])
    return intrinsic @ np.c_[rotation, -rotation @ CAMERA]


def project(p: np.ndarray, x: float, y: float, z: float = 0.0) -> np.ndarray:
    u = p @ [x, y, z, 1.0]
    return u[:2] / u[2]


def _quad(image: np.ndarray, p: np.ndarray, x0, y0, x1, y1, colour) -> None:
    corners = [project(p, *c) for c in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    cv2.fillConvexPoly(
        image, np.round(np.array(corners) * 16).astype(np.int32), colour, cv2.LINE_AA, 4
    )


def _court(image: np.ndarray, p: np.ndarray, x: float) -> None:
    """Paint one court with its left edge at ``x``; every line lies inside its outer edge."""
    white = (235, 235, 235)
    _quad(image, p, x - 0.3, -0.5, x + g.COURT_WIDTH + 0.3, g.COURT_LENGTH + 0.5, (80, 110, 55))
    for y in (
        0.0,
        g.LONG_SERVICE_INSET,
        g.NEAR_SHORT,
        g.FAR_SHORT - LINE,
        g.COURT_LENGTH - g.LONG_SERVICE_INSET - LINE,
        g.COURT_LENGTH - LINE,
    ):
        _quad(image, p, x, y, x + g.COURT_WIDTH, y + LINE, white)
    for left in (0.0, g.SINGLES_LEFT, g.SINGLES_RIGHT - LINE, g.COURT_WIDTH - LINE):
        _quad(image, p, x + left, 0, x + left + LINE, g.COURT_LENGTH, white)
    for y0, y1 in ((0.0, g.NEAR_SHORT), (g.FAR_SHORT, g.COURT_LENGTH)):
        middle = x + g.CENTRE_X
        _quad(image, p, middle - LINE / 2, y0, middle + LINE / 2, y1, white)


def background(p: np.ndarray) -> np.ndarray:
    rng = np.random.default_rng(7)
    image = np.full((HEIGHT, WIDTH, 3), (150, 160, 165), np.uint8)
    horizon = int(project(p, g.CENTRE_X, 16.5)[1])
    image[horizon:] = (70, 105, 150)
    _court(image, p, 0.0)
    _court(image, p, 7.6)
    grain = cv2.resize(rng.normal(0, 5, (HEIGHT // 4, WIDTH // 4)), (WIDTH, HEIGHT))
    return np.clip(image + grain[..., None], 0, 255).astype(np.uint8)


def _draw_net(image: np.ndarray, p: np.ndarray) -> None:
    def pt(x, z):
        return tuple(np.round(project(p, x, g.NET_Y, z)).astype(int).tolist())

    mesh = image.copy()
    for x in np.arange(0, g.COURT_WIDTH + 0.01, 0.12):
        cv2.line(mesh, pt(x, 0.76), pt(x, 1.52), (30, 30, 30), 1, cv2.LINE_AA)
    for z in np.arange(0.76, 1.52, 0.12):
        cv2.line(mesh, pt(0, z), pt(g.COURT_WIDTH, z), (30, 30, 30), 1, cv2.LINE_AA)
    cv2.addWeighted(mesh, 0.6, image, 0.4, 0, image)
    cv2.line(image, pt(0, 1.524), pt(g.COURT_WIDTH, 1.524), (240, 240, 240), 2, cv2.LINE_AA)
    for x in (0.0, g.COURT_WIDTH):
        cv2.line(image, pt(x, 0), pt(x, 1.55), (60, 60, 60), 3, cv2.LINE_AA)


@dataclass(eq=False)  # holds an array
class Cutout:
    rgba: np.ndarray  # float32, colour premultiplied by alpha
    contact: tuple[float, float]
    metres_per_px: float


def _fetch(name: str, folder: Path) -> Path:
    spec = ASSETS[name]
    path = folder / spec["file"]
    if not path.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        request = urllib.request.Request(spec["url"], headers={"User-Agent": "demo-assets/1.0"})
        with urllib.request.urlopen(request, timeout=60) as response:
            path.write_bytes(response.read())
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != spec["sha256"]:
        raise RuntimeError(f"{path} is not the expected photo (sha256 {digest})")
    return path


def _remove_white(image: np.ndarray) -> np.ndarray:
    """Alpha mask for a subject photographed on pure white (GrabCut)."""
    near_white = (image.min(axis=2) >= 249).astype(np.uint8)
    _, labels = cv2.connectedComponents(near_white)
    border = np.unique(np.r_[labels[0], labels[-1], labels[:, 0], labels[:, -1]])
    outside = np.isin(labels, border[border != 0])
    mask = np.where(outside, cv2.GC_BGD, cv2.GC_PR_FGD).astype(np.uint8)
    mask[cv2.erode((image.min(axis=2) < 200).astype(np.uint8), None, iterations=2) > 0] = cv2.GC_FGD
    cv2.setRNGSeed(0)
    cv2.grabCut(image, mask, None, np.zeros((1, 65)), np.zeros((1, 65)), 5, cv2.GC_INIT_WITH_MASK)
    alpha = np.isin(mask, (cv2.GC_FGD, cv2.GC_PR_FGD)).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(alpha)
    keep = [i for i in range(1, count) if stats[i, cv2.CC_STAT_AREA] > 2000]
    return np.isin(labels, keep).astype(np.uint8) * 255


def load_cutout(name: str, folder: Path) -> Cutout:
    spec = ASSETS[name]
    image = cv2.imread(str(_fetch(name, folder)), cv2.IMREAD_UNCHANGED)
    if image is None:
        raise RuntimeError(f"Could not read the {name} photo")
    if image.shape[2] == 3:
        image = np.dstack([image, _remove_white(image)])
    # shrink once: nobody is ever drawn taller than this, and it makes rendering much faster
    shrink = min(1.0, 700 / image.shape[0])
    premultiplied = image.astype(np.float32)
    premultiplied[..., :3] *= premultiplied[..., 3:] / 255
    size = (round(image.shape[1] * shrink), round(image.shape[0] * shrink))
    premultiplied = cv2.resize(premultiplied, size, interpolation=cv2.INTER_AREA)
    fx, fy = size[0] / image.shape[1], size[1] / image.shape[0]
    contact = (spec["contact"][0] * fx, spec["contact"][1] * fy)
    metres_per_px = spec["height_m"] / ((spec["bottom"] - spec["top"]) * fy)
    return Cutout(premultiplied, contact, metres_per_px)


def _paste(image: np.ndarray, p: np.ndarray, cut: Cutout, x, y, z, mirrored: bool) -> tuple:
    """Draw a person with feet at (x, y, z). Returns the pixel box."""
    base = project(p, x, y, z)
    # pixels per metre of height at this distance
    ppm = np.linalg.norm(project(p, x, y, z + 1.0) - base)
    scale = cut.metres_per_px * ppm
    rgba, (cx, cy) = cut.rgba, cut.contact
    if mirrored:
        rgba, cx = rgba[:, ::-1], rgba.shape[1] - 1 - cx
    # shrink with area averaging to twice the final size, then place with sub-pixel accuracy
    size = (max(1, round(rgba.shape[1] * scale * 2)), max(1, round(rgba.shape[0] * scale * 2)))
    small = cv2.resize(np.ascontiguousarray(rgba), size, interpolation=cv2.INTER_AREA)
    fx, fy = size[0] / rgba.shape[1], size[1] / rgba.shape[0]
    left, top = base[0] - cx * fx / 2, base[1] - cy * fy / 2
    # work only inside the part of the frame the person covers
    x0, y0 = max(int(left), 0), max(int(top), 0)
    x1 = min(int(np.ceil(left + size[0] / 2)) + 2, WIDTH)
    y1 = min(int(np.ceil(top + size[1] / 2)) + 2, HEIGHT)
    shift = np.array([[0.5, 0, left - x0], [0, 0.5, top - y0]], dtype=float)
    layer = cv2.warpAffine(small, shift, (x1 - x0, y1 - y0), flags=cv2.INTER_LINEAR)
    alpha = layer[..., 3:] / 255
    window = image[y0:y1, x0:x1]
    window[:] = np.clip(layer[..., :3] + window * (1 - alpha), 0, 255).astype(np.uint8)
    ys, xs = np.nonzero(layer[..., 3] > 127)
    return (x0 + xs.min(), y0 + ys.min(), x0 + xs.max(), y0 + ys.max())


def render(
    t: float, p: np.ndarray, floor: np.ndarray, cutouts: dict
) -> tuple[np.ndarray, dict, dict]:
    image = floor.copy()
    people = {}
    for name in WAYPOINTS:
        x, y = position(name, t)
        people[name] = {"x": x, "y": y, "airborne": lift(name, t) > 0.02}
    boxes = {}
    net_drawn = False
    for name in sorted(people, key=lambda n: -people[n]["y"]):
        if not net_drawn and people[name]["y"] < g.NET_Y:
            _draw_net(image, p)
            net_drawn = True
        look, mirrored = LOOKS[name]
        person = people[name]
        boxes[name] = _paste(
            image, p, cutouts[look], person["x"], person["y"], lift(name, t), mirrored
        )
    if not net_drawn:
        _draw_net(image, p)
    return image, people, boxes


def court_to_pixel(p: np.ndarray) -> np.ndarray:
    return p[:, [0, 1, 3]]


def generate(out_dir: str | Path = "data/demo", duration_s: float = DURATION_S) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cutouts = {name: load_cutout(name, out_dir / "assets") for name in ASSETS}
    p = camera_matrix()
    floor = background(p)
    rng = np.random.default_rng(1)
    video_path = out_dir / "demo.mp4"
    frames, boxes_by_time = [], {}
    with av.open(str(video_path), "w") as container:
        stream = container.add_stream("libx264", rate=Fraction(FPS, 1))
        stream.width, stream.height, stream.pix_fmt = WIDTH, HEIGHT, "yuv420p"
        stream.options = {"crf": "20", "preset": "veryfast", "g": "30"}
        for i in range(round(duration_s * FPS)):
            t = i / FPS
            image, people, boxes = render(t, p, floor, cutouts)
            noisy = image + rng.normal(0, NOISE_SIGMA, image.shape[:2])[..., None]
            noisy = np.clip(noisy, 0, 255).astype(np.uint8)
            frame = av.VideoFrame.from_ndarray(noisy, format="bgr24")
            for packet in stream.encode(frame):
                container.mux(packet)
            for name in ("me", "opponent"):
                people[name]["side"] = "near" if people[name]["y"] < g.NET_Y else "far"
            frames.append({"t": t, **people})
            boxes_by_time[i] = boxes
        for packet in stream.encode():
            container.mux(packet)

    clicks = []
    for t in (0.0, END_CHANGE[1]):
        i = round(t * FPS)
        if i in boxes_by_time:
            x1, y1, x2, y2 = boxes_by_time[i]["me"]
            clicks.append({"t": t, "px": float((x1 + x2) / 2), "py": float(y1 + 0.4 * (y2 - y1))})
    c2p = court_to_pixel(p)
    truth = {
        "fps": FPS,
        "width": WIDTH,
        "height": HEIGHT,
        "homography": (np.linalg.inv(c2p)).tolist(),
        "court_points": {
            c.id: [round(float(v), 2) for v in project(p, c.x, c.y)] for c in g.COURT_POINTS
        },
        "clicks": clicks,
        "stand_still": [list(STILL)],
        "end_change": list(END_CHANGE),
        "frames": frames,
    }
    (out_dir / "truth.json").write_text(json.dumps(truth), encoding="utf-8")
    return video_path


if __name__ == "__main__":
    path = generate()
    print(f"wrote {path} and {path.parent / 'truth.json'}")
