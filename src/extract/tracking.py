"""Floor positions, court filter, airborne flag and identity by court side.

Foot position: for each foot, the midpoint of the heel and the mean of its toes (Halpe26),
using whichever is confident; the two feet are averaged. Ankles are the fallback. Ankles sit
about 0.1 m above the floor, so they place a player slightly too far from the camera.

Airborne (a rough, causal heuristic, not validated on real footage): the lower foot rises in
the picture by more than 0.12 body heights, faster than 1.2 body heights a second, compared
with the last grounded frame. It ends when the foot is back within 0.06 body heights, when it
has been coming down and stops (someone who moves while in the air does not land where they
took off), or after 1 s. Small hops are missed, and a very fast retreat from the camera can
trigger it.

Identity (DECISIONS 12): a click fixes which side of the net the owner is on. The owner is
the person on that side, the opponent the one on the other. Anything unclear is a gap. A change
of ends is caught by the clothing check in :mod:`extract.appearance`, where clothing allows.
The same clothing check must also confirm each person before they are accepted (see
:class:`SideTracker`), so that a third person cannot take a player's place.
"""

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from extract.geometry import COURT_LENGTH, COURT_WIDTH, MARGIN, NET_Y, apply_homography

SCORE_MIN = 0.3
L_ANKLE, R_ANKLE = 15, 16
# (heel, (big toe, small toe)) for the left and right foot
FEET = ((24, (20, 22)), (25, (21, 23)))
L_HIP, R_HIP = 11, 12

HEADROOM_M = 2.5
MAX_POSED = 6

CLEAR_DISTANCE_M = 1.5
CLEAR_MARGIN_M = 1.0
LOCK_GAP_S = 0.35  # accepted this recently: still following the same person
LOCK_BASE_M, LOCK_SPEED_MPS = 0.6, 7.0
# picking someone up again after losing them: (base, metres a second, most)
REACH_MATCHED = (1.0, 4.0, 3.0)  # clothing matches
REACH_UNSEEN = (0.75, 3.0, 2.5)  # there is no clothing reference: position is all there is
BRIDGE_S, BRIDGE_SPEED_MPS = 0.6, 2.0  # a short miss with nobody near: position still holds
CONTEST_M = 1.5  # someone this close to the player could be mistaken for them
CONTINUE_MAX_M = 1.4  # farthest that position alone can carry a player: inside CONTEST_M
OTHER_MEMORY_S = 2.0
OTHER_REACH_M = 0.75


def side_of(y: float) -> str:
    return "near" if y < NET_Y else "far"


def on_court(xy: tuple[float, float], margin: float = MARGIN) -> bool:
    x, y = xy
    return -margin <= x <= COURT_WIDTH + margin and -margin <= y <= COURT_LENGTH + margin


def _to_court(p2c: np.ndarray, pixel: np.ndarray) -> tuple[float, float] | None:
    out, valid = apply_homography(p2c, pixel)
    return (float(out[0, 0]), float(out[0, 1])) if valid[0] else None


def foot_point(
    keypoints: np.ndarray, scores: np.ndarray, p2c: np.ndarray, width: int, height: int
) -> tuple[tuple[float, float] | None, tuple[float, float] | None]:
    """``(foot pixel, court position)``, both None if no foot is visible enough."""

    def seen(i: int) -> bool:
        x, y = keypoints[i]
        return scores[i] >= SCORE_MIN and 0 <= x < width - 1 and 0 <= y < height - 2

    feet = []
    for heel, toes in FEET:
        parts = []
        if seen(heel):
            parts.append(keypoints[heel])
        visible_toes = [keypoints[i] for i in toes if seen(i)]
        if visible_toes:
            parts.append(np.mean(visible_toes, axis=0))
        if parts:
            feet.append(np.mean(parts, axis=0))
    if not feet:
        feet = [keypoints[i] for i in (L_ANKLE, R_ANKLE) if seen(i)]
    if not feet:
        return None, None
    pixel = np.mean(feet, axis=0)
    court = _to_court(p2c, pixel)
    if court is None:
        return None, None
    return (float(pixel[0]), float(pixel[1])), court


def lowest_foot_v(keypoints: np.ndarray, scores: np.ndarray) -> float | None:
    indices = [L_ANKLE, R_ANKLE, 20, 21, 22, 23, 24, 25]
    values = [keypoints[i, 1] for i in indices if scores[i] >= SCORE_MIN]
    return float(max(values)) if values else None


def worth_posing(box: np.ndarray, p2c: np.ndarray, frame_height: int) -> float | None:
    """A rank (lower is better) if the box may stand on this court, else None.

    Deliberately loose: feet can be cut off at the bottom of the frame, and a player in the
    air projects beyond where they really are.
    """
    if box[3] >= frame_height - 4:
        return 0.0
    court = _to_court(p2c, np.array([(box[0] + box[2]) / 2, box[3]]))
    if court is None:
        return None
    x, y = court
    slack = MARGIN + 1.5
    if not (-slack <= x <= COURT_WIDTH + slack and -slack <= y <= COURT_LENGTH + MARGIN + 3.0):
        return None
    return float(np.hypot(x - COURT_WIDTH / 2, y - NET_Y))


def crop_region(p2c: np.ndarray, width: int, height: int) -> tuple[int, int, int, int]:
    """Pixel rectangle holding the court plus margin and room for standing players."""
    c2p = np.linalg.inv(p2c)
    xs = np.linspace(-MARGIN, COURT_WIDTH + MARGIN, 9)
    ys = np.linspace(-MARGIN, COURT_LENGTH + MARGIN, 17)
    edge = np.array(
        [(x, y) for y in ys for x in xs if x in (xs[0], xs[-1]) or y in (ys[0], ys[-1])]
    )
    floor, v1 = apply_homography(c2p, edge)
    left, v2 = apply_homography(c2p, edge - [0.5, 0])
    right, v3 = apply_homography(c2p, edge + [0.5, 0])
    valid = v1 & v2 & v3
    if not valid.any():
        return 0, 0, width, height
    floor = floor[valid]
    # pixels per metre across the court, used as the vertical scale of a person there
    ppm = np.linalg.norm(right[valid] - left[valid], axis=1)
    x1 = int(max(0, np.floor((floor[:, 0] - 0.6 * ppm).min())))
    x2 = int(min(width, np.ceil((floor[:, 0] + 0.6 * ppm).max())))
    y1 = int(max(0, np.floor((floor[:, 1] - HEADROOM_M * ppm).min())))
    y2 = int(min(height, np.ceil((floor[:, 1] + 0.3 * ppm).max())))
    # if the court does not fill enough of the frame to make sense, use everything
    if x2 - x1 < 64 or y2 - y1 < 64:
        return 0, 0, width, height
    return x1, y1, x2, y2


class AirborneDetector:
    RISE = 0.12
    RATE = 1.2
    LANDED = 0.06
    STILL = 0.02
    MAX_S = 1.0

    def __init__(self) -> None:
        self._ground: tuple[float, float] | None = None
        self._since: float | None = None
        self._falling = False
        self._last_v = 0.0

    def reset(self) -> None:
        self._ground, self._since = None, None

    def update(self, t: float, foot_v: float | None, body_height: float) -> bool:
        if foot_v is None or body_height <= 0:
            self.reset()
            return False
        if self._ground is None:
            self._ground = (t, foot_v)
            return False
        ground_t, ground_v = self._ground
        rise = (ground_v - foot_v) / body_height
        if self._since is None:
            dt = t - ground_t
            if 0 < dt <= 0.35 and rise > self.RISE and rise / dt > self.RATE:
                self._since, self._falling, self._last_v = t, False, foot_v
                return True
        elif rise >= self.LANDED and t - self._since <= self.MAX_S:
            falling = (foot_v - self._last_v) / body_height > self.STILL
            stopped_falling = self._falling and not falling
            self._falling, self._last_v = falling, foot_v
            if not stopped_falling:
                return True
        self._ground, self._since = (t, foot_v), None
        return False


@dataclass
class Candidate:
    index: int
    xy: tuple[float, float]
    # how the clothing compares with this player's: None when no signature exists to compare
    verdict: str | None = None  # see extract.looks.Profile.judge


def _apart(a: tuple[float, float], b: tuple[float, float]) -> float:
    return float(np.hypot(a[0] - b[0], a[1] - b[1]))


def match_click(
    px: float, py: float, boxes: list[np.ndarray], courts: list[tuple[float, float] | None]
) -> int | None:
    """Index of the on-court person the click points at, or None if unclear."""
    ranked = []
    for i, (box, court) in enumerate(zip(boxes, courts, strict=True)):
        x1, y1, x2, y2 = box
        outside = np.hypot(max(x1 - px, 0, px - x2), max(y1 - py, 0, py - y2))
        if court is None or not on_court(court) or outside > 0.25 * (y2 - y1):
            continue
        centre = np.hypot(px - (x1 + x2) / 2, (py - (y1 + y2) / 2) / 2)
        ranked.append((outside, centre / max(x2 - x1, 1), i))
    if not ranked:
        return None
    ranked.sort()
    if len(ranked) > 1:
        (out1, c1, i1), (out2, c2, i2) = ranked[0], ranked[1]
        close = out2 - out1 < 5 and c2 - c1 < 0.15
        if close and side_of(courts[i1][1]) != side_of(courts[i2][1]):
            return None
    return ranked[0][2]


@dataclass
class Choice:
    candidate: Candidate | None
    reason: str | None = None
    tentative: bool = False  # position says it is them, clothing has not confirmed it


Crowded = Callable[[tuple[float, float], int | None], bool]


def _alone(xy: tuple[float, float], skip: int | None) -> bool:
    return False


class SideTracker:
    """Follows one player on one side of the net.

    A positive clothing match ("yes") is accepted where the player could be. Anything weaker
    is accepted only as continuity: the track is unbroken (or missed for a moment) and nobody
    has come near the player since the last clear match. Once somebody has ("contested"),
    nothing but a clear match is accepted until one is seen with nobody near. People who were
    seen at the same time as the player are never taken for them by position.
    """

    def __init__(self, who: str) -> None:
        self._who = who
        self.reset()

    def reset(self) -> None:
        self._last: tuple[float, tuple[float, float]] | None = None
        self.contested = False
        self._pending: tuple[float, tuple[float, float]] | None = None
        self._others: list[tuple[float, tuple[float, float]]] = []

    def seed(self, t: float, xy: tuple[float, float], contested: bool = False) -> None:
        self._last = (t, xy)
        self.contested, self._pending, self._others = contested, None, []

    def near_last(self, xy: tuple[float, float], t: float) -> bool:
        """Whether ``xy`` is where the player was just followed."""
        if self._last is None or t - self._last[0] > BRIDGE_S:
            return False
        return _apart(xy, self._last[1]) <= LOCK_BASE_M + BRIDGE_SPEED_MPS * (t - self._last[0])

    def _clearest(self, candidates: list[Candidate]) -> Candidate | None:
        """The only one, or the nearest when the rest are clearly farther away."""
        if len(candidates) == 1:
            return candidates[0]
        if not candidates or self._last is None:
            return None
        ranked = sorted((_apart(c.xy, self._last[1]), i) for i, c in enumerate(candidates))
        (first, i), (second, _) = ranked[0], ranked[1]
        if first <= CLEAR_DISTANCE_M and second - first >= CLEAR_MARGIN_M:
            return candidates[i]
        return None

    def _follow(self, t: float, candidates: list[Candidate], crowded: Crowded) -> Choice | None:
        """Carry on with the person just followed (or missed only for a moment)."""
        if self._last is None:
            return None
        then, xy = self._last
        dt = t - then
        if not 0 <= dt <= BRIDGE_S:
            return None
        speed = LOCK_SPEED_MPS if dt <= LOCK_GAP_S else BRIDGE_SPEED_MPS
        near = [c for c in candidates if _apart(c.xy, xy) <= LOCK_BASE_M + speed * dt]
        matched = [c for c in near if c.verdict == "yes"]
        if matched:
            pick = self._clearest(matched)
            return Choice(pick) if pick else None
        within = min(LOCK_BASE_M + speed * dt, CONTINUE_MAX_M)
        usable = [
            c
            for c in near
            if c.verdict != "no" and _apart(c.xy, xy) <= within and not self._seen_apart(t, c.xy)
        ]
        if self.contested or len(usable) != 1 or crowded(usable[0].xy, usable[0].index):
            return None
        return Choice(usable[0], tentative=True)

    def _seen_apart(self, t: float, xy: tuple[float, float]) -> bool:
        """Whether whoever stands at ``xy`` was seen at the same time as the player."""
        return any(
            _apart(xy, other) <= OTHER_REACH_M + 2.0 * max(t - then, 0)
            for then, other in self._others
        )

    def _acquire(self, t: float, candidates: list[Candidate]) -> Candidate | None:
        matched = [c for c in candidates if c.verdict == "yes"]
        usable = matched or [
            c for c in candidates if c.verdict is None and not self._seen_apart(t, c.xy)
        ]
        if self._last is None:  # never seen yet
            return usable[0] if len(usable) == 1 else None
        then, last_xy = self._last
        base, speed, most = REACH_MATCHED if matched else REACH_UNSEEN
        reach = min(base + speed * (t - then), most)
        within = [c for c in usable if _apart(c.xy, last_xy) <= reach]
        if within:
            return self._clearest(within)
        if not matched or len(usable) != 1:
            self._pending = None
            return None
        # far from where they were: the clothing must say so twice running
        pending, self._pending = self._pending, (t, usable[0].xy)
        if pending and t - pending[0] <= LOCK_GAP_S and _apart(usable[0].xy, pending[1]) <= 1.5:
            return usable[0]
        return None

    def _why_not(self, candidates: list[Candidate]) -> str:
        if not candidates:
            return f"no one seen on {self._who} side"
        verdicts = [c.verdict for c in candidates]
        if all(v == "no" for v in verdicts):
            return f"the person on {self._who} side does not match the clothing"
        if len(candidates) > 1:
            return f"more than one person on {self._who} side"
        if "ambiguous" in verdicts:
            return f"someone on {self._who} side is dressed too alike to tell apart"
        if verdicts[0] in ("maybe", "unclear"):
            return f"could not confirm who is on {self._who} side"
        return f"position jumped on {self._who} side"

    def _remember_others(
        self, t: float, candidates: list[Candidate], chosen: Candidate | None
    ) -> None:
        others = [(then, xy) for then, xy in self._others if t - then <= OTHER_MEMORY_S]
        for c in candidates:
            if c is chosen or (chosen and _apart(c.xy, chosen.xy) < 0.6):
                continue
            near = [i for i, (_, xy) in enumerate(others) if _apart(c.xy, xy) <= 1.0]
            if near:
                others[near[0]] = (t, c.xy)
            elif chosen:  # only someone seen together with the player is surely not them
                others.append((t, c.xy))
        if chosen:
            others = [(then, xy) for then, xy in others if _apart(xy, chosen.xy) >= 0.6]
        self._others = others

    def select(self, t: float, candidates: list[Candidate], crowded: Crowded = _alone) -> Choice:
        choice = self._follow(t, candidates, crowded)
        if choice is None:
            found = self._acquire(t, candidates)
            choice = Choice(found) if found else Choice(None, self._why_not(candidates))
        chosen = choice.candidate
        if chosen:
            near = crowded(chosen.xy, chosen.index)
            if near:
                self.contested = True
            elif chosen.verdict == "yes":
                self.contested = False
            self._last, self._pending = (t, chosen.xy), None
        elif self._last and crowded(self._last[1], None):
            self.contested = True
        self._remember_others(t, candidates, chosen)
        return choice
