"""Clothing colour check on top of the court-side rule (DECISIONS 15).

Signature: colour histograms of the torso (between shoulders and hips) and the legs, located
with the pose keypoints. Every pixel is divided, channel by channel, by the typical colour of
the court area in the same frame, so a change in the hall lighting mostly cancels out. The
colour balance counts for more than brightness.

Check: a click gives the owner's signature. The opponent's is learned while both players are
visible. If the person on the owner's side then looks clearly more like the opponent (or the
person on the far side like the owner) for several samples, nobody is labelled until a new
click, and the doubtful samples are withdrawn. The side is never switched automatically.
Limit: players dressed alike cannot be told apart; only the side rule applies then.
"""

from typing import Any

import cv2
import numpy as np

SCORE_MIN = 0.5
SHOULDERS, HIPS = (5, 6), (11, 12)
LEG_SEGMENTS = ((11, 13), (13, 15), (12, 14), (14, 16))
EPS = 8.0
CHROMA_BINS, CHROMA_RANGE = 8, 1.2
LUMA_BINS, LUMA_RANGE = 12, 2.0
PART_SIZE = CHROMA_BINS**2 + LUMA_BINS
MIN_PIXELS = 20

SAME = 0.35  # at most this far from your signature: taken to be you while learning
SEPARABLE = 0.30  # signatures closer than this cannot be told apart
CLEAR = 0.35  # "clearly more like": by this share of the distance between the two
SUSTAINED = 4
MISMATCH = 0.34  # farther than this: certainly not them
ADAPT_BELOW = 0.20
LEARN_SAMPLES = 5
ADAPT = 0.05

SWAP_REASON = "You may have changed ends. Click yourself to continue."
LOST_REASON = "We lost you. Click yourself to continue."
MISSED_REASON = "Your click did not match one player on court. Click yourself to continue."
CORRECTED_REASON = "You said this was not you. Click yourself to continue."
LOST_S = 3.0  # people on your side, none of them you, for this long: ask
SIMILAR_MESSAGE = (
    "You and your opponent look too alike to tell apart by clothing, so only the court side "
    "is used. Click yourself after every change of ends."
)


def reference_colour(court_area: np.ndarray) -> np.ndarray:
    return np.median(court_area[::8, ::8].reshape(-1, 3), axis=0).astype(np.float32)


def _histograms(pixels: np.ndarray, reference: np.ndarray) -> np.ndarray:
    ratio = np.log((pixels.astype(np.float32) + EPS) / (reference + EPS))
    blue, green, red = ratio[:, 0], ratio[:, 1], ratio[:, 2]
    limit = CHROMA_RANGE - 1e-3
    chroma = np.histogram2d(
        np.clip(red - green, -limit, limit),
        np.clip(blue - green, -limit, limit),
        bins=CHROMA_BINS,
        range=[[-CHROMA_RANGE, CHROMA_RANGE]] * 2,
    )[0].astype(np.float32)
    chroma = cv2.GaussianBlur(chroma, (5, 5), 0.8)
    luma_limit = LUMA_RANGE - 1e-3
    luma = np.histogram(
        np.clip(ratio.mean(axis=1), -luma_limit, luma_limit),
        bins=LUMA_BINS,
        range=(-LUMA_RANGE, LUMA_RANGE),
    )[0].astype(np.float32)
    luma = cv2.GaussianBlur(luma[None], (5, 1), 1.0)[0]
    return np.r_[chroma.ravel() / chroma.sum(), luma / luma.sum()]


def signature(
    image: np.ndarray, keypoints: list[tuple[float, float, float]], reference: np.ndarray
) -> np.ndarray | None:
    """Torso and leg histograms (legs zero if unseen), or None without a clear torso."""
    points = np.array(keypoints, dtype=float)
    if (points[[*SHOULDERS, *HIPS], 2] < SCORE_MIN).any():
        return None
    xy = points[:, :2]
    torso = xy[[SHOULDERS[0], SHOULDERS[1], HIPS[1], HIPS[0]]]
    torso = torso.mean(axis=0) + 0.85 * (torso - torso.mean(axis=0))
    length = np.linalg.norm(xy[list(SHOULDERS)].mean(axis=0) - xy[list(HIPS)].mean(axis=0))
    height, width = image.shape[:2]
    x0, y0 = np.clip(np.floor(xy[5:17].min(axis=0) - 2), 0, [width, height]).astype(int)
    x1, y1 = np.clip(np.ceil(xy[5:17].max(axis=0) + 3), 0, [width, height]).astype(int)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    patch = image[y0:y1, x0:x1]
    offset = np.array([x0, y0])

    mask = np.zeros(patch.shape[:2], np.uint8)
    cv2.fillConvexPoly(mask, cv2.convexHull(np.round(torso - offset).astype(np.int32)), 1)
    if mask.sum() < MIN_PIXELS:
        return None
    out = np.zeros(2 * PART_SIZE, np.float32)
    out[:PART_SIZE] = _histograms(patch[mask > 0], reference)

    mask[:] = 0
    thickness = max(1, int(round(0.15 * length)))
    for a, b in LEG_SEGMENTS:
        if points[a, 2] >= SCORE_MIN and points[b, 2] >= SCORE_MIN:
            start, end = (tuple(np.round(xy[i] - offset).astype(int).tolist()) for i in (a, b))
            cv2.line(mask, start, end, 1, thickness)
    if mask.sum() >= MIN_PIXELS:
        out[PART_SIZE:] = _histograms(patch[mask > 0], reference)
    return out


def _bhattacharyya(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.sqrt(max(0.0, 1.0 - np.sqrt(a * b).sum())))


def distance(a: np.ndarray, b: np.ndarray) -> float:
    """0 for identical clothing colours, towards 1 for nothing in common."""
    total = weight = 0.0
    for start, part_weight in ((0, 0.6), (PART_SIZE, 0.4)):
        pa, pb = a[start : start + PART_SIZE], b[start : start + PART_SIZE]
        if not pa.any() or not pb.any():
            continue
        split = CHROMA_BINS**2
        value = 0.65 * _bhattacharyya(pa[:split], pb[:split])
        value += 0.35 * _bhattacharyya(pa[split:], pb[split:])
        total += part_weight * value
        weight += part_weight
    return total / weight if weight else 1.0


def _blend(old: np.ndarray, new: np.ndarray, alpha: float) -> np.ndarray:
    out = old + alpha * (new - old)
    for start in (0, PART_SIZE):  # a part missing on one side is taken from the other
        part = slice(start, start + PART_SIZE)
        if not old[part].any():
            out[part] = new[part]
        elif not new[part].any():
            out[part] = old[part]
    return out


class IdentityCheck:
    """State of the clothing check; saved with the run so that it survives a resume."""

    def __init__(self) -> None:
        self.mine: np.ndarray | None = None
        self.theirs: np.ndarray | None = None
        self._learning: list[np.ndarray] = []
        self.too_similar = False
        self.told_similar = False
        # what the user is told: holds through a new click until the outfits prove different
        self.alike = False
        self.needs_identity = False
        self.reason = SWAP_REASON  # why a click is wanted
        self.must_click = False  # the owner disowned the labels: clothing cannot settle it
        self.unmatched = 0  # samples with people on your side since you were last confirmed
        self.unmatched_from: int | None = None
        self.declined = False  # you chose to carry on without answering this doubt
        self.doubt_from: int | None = None  # first unconfirmed sample since you were confirmed
        self.doubts = 0
        self.confirmations = 0

    def click(self, clicked: np.ndarray | None) -> None:
        if clicked is not None:
            self.mine = clicked
        self.too_similar = self.needs_identity = self.declined = self.must_click = False
        self.doubt_from, self.doubts, self.confirmations = None, 0, 0
        self._learning = []
        self.unmatched, self.unmatched_from = 0, None
        if self.theirs is not None and self.mine is not None:
            if distance(self.mine, self.theirs) < SEPARABLE:
                self.theirs = None
            else:
                self.alike = False

    def ask(self, reason: str) -> None:
        self.needs_identity, self.declined, self.reason = True, False, reason
        self.confirmations = 0

    def missed(self, k: int, limit: int) -> bool:
        """A sample with people on your side, none accepted. True when it is time to ask."""
        if self.unmatched_from is None:
            self.unmatched_from = k
        self.unmatched += 1
        if self.needs_identity or self.unmatched < limit:
            return False
        self.ask(LOST_REASON)
        return True

    def found(self) -> None:
        self.unmatched, self.unmatched_from = 0, None

    def _looks_like(self, seen: np.ndarray | None) -> int:
        """1 for you, -1 for the opponent, 0 if unclear."""
        if seen is None:
            return 0
        margin = CLEAR * distance(self.mine, self.theirs)
        to_me, to_them = distance(seen, self.mine), distance(seen, self.theirs)
        lead = to_them - to_me
        # a stranger resembles neither, and must not read as a change of ends
        if lead > margin and to_me <= MISMATCH:
            return 1
        return -1 if lead < -margin and to_them <= MISMATCH else 0

    def observe(
        self,
        k: int,
        on_my_side: np.ndarray | None,
        on_their_side: np.ndarray | None,
        confirmed: bool = False,
    ) -> str | None:
        """Feed one sample. Returns "flag" (ends changed), "clear", "similar" or None."""
        if self.mine is None:
            self.mine = on_my_side
            return None
        compare = self.theirs is not None and not self.too_similar
        mine = self._looks_like(on_my_side) if compare else 0
        theirs = self._looks_like(on_their_side) if compare else 0
        if confirmed and on_my_side is not None and theirs != 1:
            if distance(on_my_side, self.mine) <= ADAPT_BELOW:
                self.mine = _blend(self.mine, on_my_side, ADAPT)
        if self.needs_identity:
            # it settles by itself only when you are clearly back, several samples running
            if confirmed and not self.must_click and (mine == 1 or not compare):
                self.doubt_from, self.doubts = None, 0
                self.confirmations += 1
                if self.confirmations >= SUSTAINED:
                    self.needs_identity, self.confirmations = False, 0
                    self.declined = False
                    self.found()
                    return "clear"
                return None
            if mine == -1 or theirs == 1:
                self.confirmations = 0
            return None
        if self.too_similar:
            return None
        if self.theirs is None:
            return self._learn(on_my_side, on_their_side)
        if mine == 1:
            self.doubt_from, self.doubts = None, 0
            if theirs == -1 and distance(on_their_side, self.theirs) <= ADAPT_BELOW:
                self.theirs = _blend(self.theirs, on_their_side, ADAPT)
            return None
        suspicious = mine == -1 or theirs == 1
        if self.doubt_from is None and (suspicious or on_my_side is not None):
            self.doubt_from = k
        if suspicious:
            self.doubts += 1
            if self.doubts >= SUSTAINED:
                self.ask(SWAP_REASON)
                return "flag"
        return None

    def _learn(self, on_my_side, on_their_side) -> str | None:
        if on_my_side is None or on_their_side is None:
            return None
        if distance(on_my_side, self.mine) > SAME:
            return None
        self._learning.append(on_their_side)
        if len(self._learning) < LEARN_SAMPLES:
            return None
        learned = self._learning[0]
        for i, sample in enumerate(self._learning[1:], start=2):
            learned = _blend(learned, sample, 1 / i)
        self.theirs, self._learning = learned, []
        self.alike = distance(self.mine, self.theirs) < SEPARABLE
        if not self.alike:
            return None
        self.too_similar = True
        if self.told_similar:
            return None
        self.told_similar = True
        return "similar"

    def to_dict(self) -> dict[str, Any]:
        def plain(value):
            return None if value is None else [round(float(v), 6) for v in value]

        return {
            "mine": plain(self.mine),
            "theirs": plain(self.theirs),
            "learning": [plain(v) for v in self._learning],
            "too_similar": self.too_similar,
            "told_similar": self.told_similar,
            "alike": self.alike,
            "needs_identity": self.needs_identity,
            "reason": self.reason,
            "must_click": self.must_click,
            "unmatched": self.unmatched,
            "unmatched_from": self.unmatched_from,
            "declined": self.declined,
            "doubt_from": self.doubt_from,
            "doubts": self.doubts,
            "confirmations": self.confirmations,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "IdentityCheck":
        def array(value):
            return None if value is None else np.array(value, np.float32)

        check = cls()
        check.mine, check.theirs = array(data.get("mine")), array(data.get("theirs"))
        check._learning = [array(v) for v in data.get("learning", [])]
        for key in (
            "too_similar",
            "told_similar",
            "alike",
            "needs_identity",
            "reason",
            "must_click",
            "unmatched",
            "unmatched_from",
            "declined",
            "doubt_from",
            "doubts",
            "confirmations",
        ):
            setattr(check, key, data.get(key, getattr(check, key)))  # older saves lack some
        return check
