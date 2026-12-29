"""Court model, homography and calibration.

Court metres: ``x`` 0 to 6.10 left to right, ``y`` 0 (near baseline) to 13.40 (far baseline),
as seen from the camera. Every boundary is the outer edge of its line. The centre line is the
exception: it is split equally between the two service courts, so ``x = 3.05`` is its middle.

Sign convention: the pixel-to-court homography is stored with its sign chosen so that the
homogeneous ``w`` is positive for floor points in front of the camera. ``w <= 0`` means the
pixel is above the horizon (or the court point is behind the camera).
"""

from itertools import combinations

import numpy as np

from schemas.live import CalibrationPoint, CalibrationResult, CourtLine, CourtPointDef

COURT_WIDTH = 6.10
COURT_LENGTH = 13.40
SINGLES_WIDTH = 5.18
NET_Y = COURT_LENGTH / 2
SHORT_SERVICE_FROM_NET = 1.98
LONG_SERVICE_INSET = 0.76
MARGIN = 1.0

SINGLES_LEFT = (COURT_WIDTH - SINGLES_WIDTH) / 2
SINGLES_RIGHT = COURT_WIDTH - SINGLES_LEFT
CENTRE_X = COURT_WIDTH / 2
NEAR_SHORT = NET_Y - SHORT_SERVICE_FROM_NET
FAR_SHORT = NET_Y + SHORT_SERVICE_FROM_NET

MIN_POINT_SEPARATION_PX = 5.0
WARN_ERROR_M = 0.15
# what a real phone looking at a court can look like (see _camera_problem)
CAMERA_MAX_MISFIT = 0.5
CAMERA_FOCAL_RANGE = (0.3, 3.0)  # focal length over the longer side of the picture
CAMERA_HEIGHT_RANGE_M = (0.7, 12.0)
CAMERA_MAX_ROLL_DEG = 15.0
CAMERA_DOUBT = (
    "These points do not look like a court seen by a phone, so one of them may be on the wrong "
    "line. Check that the drawn lines sit on the real ones."
)
REJECT_RMS_M = 0.5


def _build_points() -> list[CourtPointDef]:
    out: list[CourtPointDef] = []
    sidelines = {
        "doubles": {"left": 0.0, "right": COURT_WIDTH},
        "singles": {"left": SINGLES_LEFT, "right": SINGLES_RIGHT},
    }
    ends = {"near": (0.0, NEAR_SHORT), "far": (COURT_LENGTH, FAR_SHORT)}

    def add(pid: str, label: str, instruction: str, x: float, y: float) -> None:
        out.append(
            CourtPointDef(
                id=pid, label=label, instruction=instruction, x=round(x, 3), y=round(y, 3)
            )
        )

    for end, (base_y, short_y) in ends.items():
        for side in ("left", "right"):
            dx, sx = sidelines["doubles"][side], sidelines["singles"][side]
            add(
                f"{end}_{side}_corner",
                f"{end.title()} {side} outer corner",
                f"Where the {end} baseline meets the {side} doubles sideline (the outermost "
                "side line). Click the outer edge of both lines: the very tip of the court.",
                dx,
                base_y,
            )
            add(
                f"{end}_{side}_singles_baseline",
                f"{end.title()} {side} singles line at baseline",
                f"Where the {end} baseline crosses the {side} singles sideline (the inner side "
                "line). Click the outer edge: the side of the singles line away from the court "
                "centre, on the edge of the baseline farthest from the net.",
                sx,
                base_y,
            )
            add(
                f"{end}_{side}_singles_short",
                f"{end.title()} {side} singles line at short service line",
                f"Where the {end} short service line (the line closest to the net on the {end} "
                f"side) crosses the {side} singles sideline. Click the outer edge of both "
                "lines: away from the court centre and away from the net.",
                sx,
                short_y,
            )
            add(
                f"{end}_{side}_doubles_short",
                f"{end.title()} {side} doubles line at short service line",
                f"Where the {end} short service line meets the {side} doubles sideline (the "
                "outermost side line). Click the outer edge of both lines: away from the court "
                "centre and away from the net.",
                dx,
                short_y,
            )
        add(
            f"{end}_centre_short",
            f"{end.title()} centre line at short service line",
            f"Where the centre line meets the {end} short service line. Click the middle of the "
            "centre line, on the outer edge of the short service line (away from the net).",
            CENTRE_X,
            short_y,
        )
        add(
            f"{end}_centre_baseline",
            f"{end.title()} centre line at baseline",
            f"Where the centre line meets the {end} baseline. Click the middle of the centre "
            "line, on the outer edge of the baseline (farthest from the net).",
            CENTRE_X,
            base_y,
        )
    for side in ("left", "right"):
        add(
            f"net_{side}",
            f"Net line at {side} doubles sideline",
            f"The spot on the floor directly under the net, on the outer edge of the {side} "
            "doubles sideline (usually the foot of the net post). Click the floor, not the net.",
            sidelines["doubles"][side],
            NET_Y,
        )
    return out


COURT_POINTS: list[CourtPointDef] = _build_points()

# name -> (start, end) in court metres
COURT_LINES: dict[str, tuple[tuple[float, float], tuple[float, float]]] = {
    "near_baseline": ((0, 0), (COURT_WIDTH, 0)),
    "far_baseline": ((0, COURT_LENGTH), (COURT_WIDTH, COURT_LENGTH)),
    "left_doubles_sideline": ((0, 0), (0, COURT_LENGTH)),
    "right_doubles_sideline": ((COURT_WIDTH, 0), (COURT_WIDTH, COURT_LENGTH)),
    "left_singles_sideline": ((SINGLES_LEFT, 0), (SINGLES_LEFT, COURT_LENGTH)),
    "right_singles_sideline": ((SINGLES_RIGHT, 0), (SINGLES_RIGHT, COURT_LENGTH)),
    "near_short_service": ((0, NEAR_SHORT), (COURT_WIDTH, NEAR_SHORT)),
    "far_short_service": ((0, FAR_SHORT), (COURT_WIDTH, FAR_SHORT)),
    "near_long_service": ((0, LONG_SERVICE_INSET), (COURT_WIDTH, LONG_SERVICE_INSET)),
    "far_long_service": (
        (0, COURT_LENGTH - LONG_SERVICE_INSET),
        (COURT_WIDTH, COURT_LENGTH - LONG_SERVICE_INSET),
    ),
    "near_centre_line": ((CENTRE_X, 0), (CENTRE_X, NEAR_SHORT)),
    "far_centre_line": ((CENTRE_X, FAR_SHORT), (CENTRE_X, COURT_LENGTH)),
    "net": ((0, NET_Y), (COURT_WIDTH, NET_Y)),
}


def court_points() -> list[CourtPointDef]:
    return [p.model_copy() for p in COURT_POINTS]


def apply_homography(h: np.ndarray, pts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Map (N, 2) points. Returns the mapped points and a mask of those with ``w > 0``."""
    pts = np.asarray(pts, dtype=float).reshape(-1, 2)
    hom = np.c_[pts, np.ones(len(pts))] @ np.asarray(h, dtype=float).T
    w = hom[:, 2]
    valid = w > 1e-9
    out = np.full((len(pts), 2), np.nan)
    out[valid] = hom[valid, :2] / w[valid, None]
    return out, valid


def _normaliser(pts: np.ndarray) -> np.ndarray:
    centre = pts.mean(axis=0)
    spread = np.sqrt(((pts - centre) ** 2).sum(axis=1)).mean()
    s = np.sqrt(2) / spread
    return np.array([[s, 0, -s * centre[0]], [0, s, -s * centre[1]], [0, 0, 1]])


def fit_homography(court: np.ndarray, pixels: np.ndarray) -> np.ndarray:
    """Court-to-pixel homography: normalised DLT, then Gauss-Newton on pixel error."""
    tc, tp = _normaliser(court), _normaliser(pixels)
    c = (np.c_[court, np.ones(len(court))] @ tc.T)[:, :2]
    p = (np.c_[pixels, np.ones(len(pixels))] @ tp.T)[:, :2]
    rows = []
    for (x, y), (u, v) in zip(c, p, strict=True):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y, -u])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y, -v])
    h = np.linalg.svd(np.array(rows))[2][-1]

    def residual(vec: np.ndarray) -> np.ndarray:
        hom = np.c_[c, np.ones(len(c))] @ vec.reshape(3, 3).T
        return (hom[:, :2] / hom[:, 2:] - p).ravel()

    for _ in range(15):
        r = residual(h)
        jac = np.empty((len(r), 9))
        for i in range(9):
            step = np.zeros(9)
            step[i] = 1e-7
            jac[:, i] = (residual(h + step) - r) / 1e-7
        delta = np.linalg.lstsq(jac, -r, rcond=1e-10)[0]
        candidate = h + delta
        candidate /= np.linalg.norm(candidate)
        if not (residual(candidate) ** 2).sum() < (r**2).sum():
            break
        h = candidate
    full = np.linalg.inv(tp) @ h.reshape(3, 3) @ tc
    w = np.c_[court, np.ones(len(court))] @ full[2]
    if np.median(w) < 0:
        full = -full
    return full / np.linalg.norm(full)


def _has_general_quad(pts: np.ndarray, tolerance: float) -> bool:
    """True if some four points have no three (nearly) on one line."""

    def triangle_height(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> float:
        area2 = abs((b - a)[0] * (c - a)[1] - (b - a)[1] * (c - a)[0])
        longest = max(np.linalg.norm(b - a), np.linalg.norm(c - b), np.linalg.norm(a - c))
        return area2 / longest if longest else 0.0

    return any(
        all(triangle_height(*pts[list(t)]) > tolerance for t in combinations(quad, 3))
        for quad in combinations(range(len(pts)), 4)
    )


def _jacobian(h: np.ndarray, x: float, y: float) -> np.ndarray:
    step = 0.01
    pts, _ = apply_homography(h, np.array([[x, y], [x + step, y], [x, y + step]]))
    return np.column_stack([(pts[1] - pts[0]) / step, (pts[2] - pts[0]) / step])


def _plausibility_problem(c2p: np.ndarray, court: np.ndarray) -> str | None:
    _, valid = apply_homography(c2p, court)
    if not valid.all():
        return "these clicks cannot come from one camera view; check each point's label"
    dets = [np.linalg.det(_jacobian(c2p, x, y)) for x, y in court]
    if all(d > 0 for d in dets):
        return "the court comes out mirrored: left and right points look swapped"
    if not all(d < 0 for d in dets):
        return "the clicks are inconsistent; check that each click matches its label"
    ends, ok = apply_homography(c2p, np.array([[CENTRE_X, 0], [CENTRE_X, COURT_LENGTH]]))
    if ok.all():
        near_scale = np.linalg.norm(_jacobian(c2p, CENTRE_X, 0)[:, 0])
        far_scale = np.linalg.norm(_jacobian(c2p, CENTRE_X, COURT_LENGTH)[:, 0])
        if ends[0, 1] <= ends[1, 1] or near_scale < 0.95 * far_scale:
            return "the near end comes out farther than the far end: near and far look swapped"
    return None


def _camera_problem(c2p: np.ndarray, court: np.ndarray, width: int, height: int) -> bool:
    """Whether no ordinary camera (square pixels, centred lens) explains the homography.

    It recovers the focal length, height above the floor and roll that the homography implies.
    A wrong intersection usually implies an impossible camera. This can only raise doubt: many
    wrong clicks are caught, not all, and a cropped video can trip it.
    """
    if (np.c_[court, np.ones(len(court))] @ c2p[2]).mean() < 0:
        c2p = -c2p
    centred = np.array([[1, 0, -width / 2], [0, 1, -height / 2], [0, 0, 1]]) @ c2p
    long_side = max(width, height)
    focal = np.geomspace(0.25, 4.0, 400) * long_side
    scale = np.stack([focal, focal, np.ones_like(focal)], axis=1)
    r1, r2 = centred[:, 0] / scale, centred[:, 1] / scale
    n1, n2 = np.linalg.norm(r1, axis=1), np.linalg.norm(r2, axis=1)
    misfit = np.abs((r1 * r2).sum(axis=1)) / (n1 * n2) + np.abs(np.log(n1 / n2))
    best = int(misfit.argmin())
    if misfit[best] > CAMERA_MAX_MISFIT:
        return True
    unit = 2.0 / (n1[best] + n2[best])
    a, b = r1[best] * unit, r2[best] * unit
    u, _, vt = np.linalg.svd(np.column_stack([a, b, np.cross(a, b)]))
    rotation = u @ vt
    position = -rotation.T @ (centred[:, 2] / scale[best] * unit)
    up = rotation[:, 2] * np.sign(position[2])
    roll = np.degrees(np.arctan2(up[0], -up[1]))
    return not (
        CAMERA_FOCAL_RANGE[0] <= focal[best] / long_side <= CAMERA_FOCAL_RANGE[1]
        and CAMERA_HEIGHT_RANGE_M[0] <= abs(position[2]) <= CAMERA_HEIGHT_RANGE_M[1]
        and abs(roll) <= CAMERA_MAX_ROLL_DEG
    )


def projected_lines(c2p: np.ndarray, width: int, height: int) -> list[CourtLine]:
    """Court lines in pixels, sampled about every 0.25 m, split where behind the camera."""
    lines: list[CourtLine] = []
    for name, (a, b) in COURT_LINES.items():
        a_, b_ = np.array(a, float), np.array(b, float)
        n = max(2, int(np.ceil(np.linalg.norm(b_ - a_) / 0.25)) + 1)
        pix, valid = apply_homography(c2p, a_ + np.linspace(0, 1, n)[:, None] * (b_ - a_))
        # points projected absurdly far outside the frame are as useless as those behind
        with np.errstate(invalid="ignore"):
            valid &= (np.abs(pix[:, 0]) < 4 * width) & (np.abs(pix[:, 1]) < 4 * height)
        run: list[tuple[float, float]] = []
        for point, good in zip(pix, valid, strict=True):
            if good:
                run.append((round(float(point[0]), 2), round(float(point[1]), 2)))
                continue
            if len(run) > 1:
                lines.append(CourtLine(name=name, points=run))
            run = []
        if len(run) > 1:
            lines.append(CourtLine(name=name, points=run))
    return lines


def _rejected(message: str) -> CalibrationResult:
    return CalibrationResult(
        ok=False,
        homography=None,
        lines=[],
        rms_error_m=None,
        max_error_m=None,
        held_out_error_m=None,
        warnings=[message],
    )


def _errors_m(c2p: np.ndarray, court: np.ndarray, pixels: np.ndarray) -> np.ndarray:
    back, valid = apply_homography(np.linalg.inv(c2p), pixels)
    err = np.linalg.norm(back - court, axis=1)
    err[~valid] = np.inf
    return err


def calibrate(points: list[CalibrationPoint], width: int, height: int) -> CalibrationResult:
    """Fit the court homography from clicked points. Errors are in court metres."""
    known = {p.id: p for p in COURT_POINTS}
    unknown = sorted({p.point_id for p in points} - set(known))
    if unknown:
        return _rejected(f"Unknown court point: {', '.join(unknown)}.")
    if len(points) < 4:
        return _rejected(f"At least 4 points are needed; got {len(points)}.")
    ids = [p.point_id for p in points]
    repeated = sorted({i for i in ids if ids.count(i) > 1})
    if repeated:
        return _rejected(f"The same court point was given twice: {', '.join(repeated)}.")
    court = np.array([[known[i].x, known[i].y] for i in ids])
    pixels = np.array([[p.px, p.py] for p in points])
    for i, j in combinations(range(len(points)), 2):
        if np.linalg.norm(pixels[i] - pixels[j]) < MIN_POINT_SEPARATION_PX:
            return _rejected(f"Two clicks are on the same spot: {ids[i]} and {ids[j]}.")
    if not _has_general_quad(court, 0.05) or not _has_general_quad(pixels, 3.0):
        return _rejected(
            "The points lie (almost) on one line. Pick 4 points where no 3 are in a straight "
            "line, for example two on each of two different lines."
        )
    c2p = fit_homography(court, pixels)
    problem = _plausibility_problem(c2p, court)
    if problem:
        return _rejected(f"Calibration rejected: {problem}.")
    errors = _errors_m(c2p, court, pixels)
    rms, worst = float(np.sqrt((errors**2).mean())), float(errors.max())
    if not rms <= REJECT_RMS_M:
        return _rejected(
            f"Calibration rejected: the fit is off by {rms:.2f} m on average. "
            f"Check the click for {ids[int(errors.argmax())]}."
        )

    warnings: list[str] = []
    held_out: float | None = None
    if len(points) == 4:
        warnings.append(
            "Only 4 points: the fit is exact by construction, so its error cannot be checked. "
            "Add a fifth point and look at the drawn lines."
        )
        if _camera_problem(c2p, court, width, height):
            warnings.append(CAMERA_DOUBT)
    else:
        left_out = []
        for i in range(len(points)):
            keep = np.arange(len(points)) != i
            if _has_general_quad(court[keep], 0.05):
                model = fit_homography(court[keep], pixels[keep])
                left_out.append(_errors_m(model, court[i : i + 1], pixels[i : i + 1])[0])
        finite = [e for e in left_out if np.isfinite(e)]
        if finite:
            held_out = float(np.sqrt(np.mean(np.square(finite))))
        if len(finite) < len(points):
            warnings.append(
                f"Held-out error could only be checked on {len(finite)} of {len(points)} points."
            )
    if worst > WARN_ERROR_M:
        warnings.append(
            f"Largest point error is {worst:.2f} m ({ids[int(errors.argmax())]}). Re-check that "
            "click; if the clicks are right, the lens may be distorting the picture."
        )
    if held_out is not None and held_out > WARN_ERROR_M:
        warnings.append(f"Held-out error is {held_out:.2f} m: positions may be that far off.")
    if ((pixels < 0) | (pixels > [width, height])).any():
        warnings.append("Some points are outside the video frame.")
    p2c = np.linalg.inv(c2p)
    p2c /= np.linalg.norm(p2c)
    return CalibrationResult(
        ok=True,
        homography=p2c.tolist(),
        lines=projected_lines(c2p, width, height),
        rms_error_m=rms,
        max_error_m=worst,
        held_out_error_m=held_out,
        warnings=warnings,
    )
