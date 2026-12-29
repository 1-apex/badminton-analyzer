"""Telling people apart by clothing, part by part and always relative to the others seen.

A *look* is a colour histogram for each visible part: torso, thighs and shins. A part that is
not visible is unknown: it never counts as matching. Someone is the player only if their parts
fit the player's own look, no visible part clearly contradicts it, and they fit it better than
they fit anyone else known. Two looks that cannot be separated give "ambiguous", never "yes".
How close "fits" is follows from how much the player's own look has varied in this video.
"""

from collections import deque
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from extract.appearance import (
    CHROMA_BINS,
    MIN_PIXELS,
    PART_SIZE,
    SCORE_MIN,
    _bhattacharyya,
    _histograms,
    signature,
)

Look = dict[str, np.ndarray]

PARTS = ("torso", "thigh", "shin")
LEGS = ("thigh", "shin")
# per part: (start, lowest, highest) distance still counted as a fit
LIMITS = {"torso": (0.20, 0.12, 0.24), "thigh": (0.18, 0.15, 0.22), "shin": (0.20, 0.16, 0.24)}
SPREAD_SAMPLES = 80
MIN_SPREAD = 10
REJECT_AT_LEAST = 0.32  # farther than this (and than twice the limit) is a clear mismatch
CLEAR = 0.35  # a rival is beaten by this share of the distance between the two looks
SAME_LOOK = 0.11  # this close on every shared part: one and the same look
MIN_SEEN = 3
GALLERY_MAX = 16
THIGHS, SHINS = ((11, 13), (12, 14)), ((13, 15), (14, 16))


def _limb(image, points, segments, low: float, high: float, thickness: int, reference):
    mask = np.zeros(image.shape[:2], np.uint8)
    xy = points[:, :2]
    for a, b in segments:
        if points[a, 2] >= SCORE_MIN and points[b, 2] >= SCORE_MIN:
            ends = (xy[a] + f * (xy[b] - xy[a]) for f in (low, high))
            start, end = (tuple(np.round(p).astype(int).tolist()) for p in ends)
            cv2.line(mask, start, end, 1, thickness)
    return _histograms(image[mask > 0], reference) if mask.sum() >= MIN_PIXELS else None


def look_of(
    image: np.ndarray, keypoints: list[tuple[float, float, float]], reference: np.ndarray
) -> Look:
    """The visible parts of one person's clothing."""
    points = np.array(keypoints, dtype=float)
    out: Look = {}
    whole = signature(image, keypoints, reference)
    if whole is not None:
        out["torso"] = whole[:PART_SIZE]
    lengths = [
        float(np.linalg.norm(points[a, :2] - points[b, :2]))
        for a, b in THIGHS
        if points[a, 2] >= SCORE_MIN and points[b, 2] >= SCORE_MIN
    ]
    if not lengths:
        return out
    thickness = max(1, int(round(0.15 * 1.3 * max(lengths))))
    for name, segments, low, high in (("thigh", THIGHS, 0.15, 1.0), ("shin", SHINS, 0.0, 0.85)):
        found = _limb(image, points, segments, low, high, thickness, reference)
        if found is not None:
            out[name] = found
    return out


def gap(a: Look, b: Look, part: str) -> float:
    """Distance of one part that both looks have."""
    split = CHROMA_BINS**2
    pa, pb = a[part], b[part]
    return 0.65 * _bhattacharyya(pa[:split], pb[:split]) + 0.35 * _bhattacharyya(
        pa[split:], pb[split:]
    )


def same_look(a: Look, b: Look) -> bool:
    shared = [p for p in PARTS if p in a and p in b]
    return "torso" in shared and all(gap(a, b, p) <= SAME_LOOK for p in shared)


def _plain(look: Look) -> dict[str, list[float]]:
    return {part: [round(float(v), 6) for v in value] for part, value in look.items()}


def _arrays(data: dict[str, list[float]]) -> Look:
    return {part: np.array(value, np.float32) for part, value in data.items()}


class Profile:
    """One player's look and how much it has varied while we were sure it was them."""

    def __init__(self) -> None:
        self.ref: Look = {}
        self.spread = {part: deque(maxlen=SPREAD_SAMPLES) for part in PARTS}

    def seed(self, look: Look) -> None:
        self.ref = dict(look)
        for values in self.spread.values():
            values.clear()

    def limit(self, part: str) -> float:
        start, low, high = LIMITS[part]
        values = self.spread[part]
        if len(values) < MIN_SPREAD:
            return start
        return float(np.clip(1.5 * np.percentile(values, 95) + 0.02, low, high))

    def reject(self, part: str) -> float:
        return max(2.0 * self.limit(part), REJECT_AT_LEAST)

    def learn(self, look: Look) -> None:
        """Feed a sample that is certainly this player (nobody else was near)."""
        for part, value in look.items():
            if part not in self.ref:
                self.ref[part] = value
                continue
            away = gap(look, self.ref, part)
            if away > self.reject(part):
                continue
            weight = max(0.05, 1.0 / (len(self.spread[part]) + 2))
            self.ref[part] = self.ref[part] + weight * (value - self.ref[part])
            self.spread[part].append(away)

    def judge(self, look: Look, rivals: list[Look]) -> str | None:
        """ "yes", "no", "maybe", "ambiguous" or "unclear"; None if nothing is known yet."""
        if not self.ref:
            return None
        shared = [p for p in PARTS if p in look and p in self.ref]
        if not shared:
            return "unclear"
        away = {p: gap(look, self.ref, p) for p in shared}
        if any(away[p] > self.reject(p) for p in shared):
            return "no"
        ambiguous = False
        for rival in rivals:
            apart = {
                p: gap(self.ref, rival, p) for p in shared if p in rival
            }  # parts that can tell the player from this rival
            apart = {p: d for p, d in apart.items() if d > self.limit(p)}
            if not apart:
                ambiguous = True
                continue
            leads = [(gap(look, rival, p) - away[p], CLEAR * d) for p, d in apart.items()]
            ours = any(lead > margin for lead, margin in leads)
            theirs = any(lead < -margin for lead, margin in leads)
            if theirs and not ours:
                return "no"
            if theirs or not ours:
                return "maybe"
        if "torso" not in shared:
            return "unclear"
        if any(away[p] > self.limit(p) for p in shared):
            return "maybe"
        if ambiguous:
            return "ambiguous"
        if any(p in self.ref for p in LEGS) and not any(p in shared for p in LEGS):
            return "unclear"  # hidden legs are unknown, not matching
        return "yes"

    def to_dict(self) -> dict[str, Any]:
        spread = {p: [round(v, 6) for v in values] for p, values in self.spread.items()}
        return {"ref": _plain(self.ref), "spread": spread}

    def load(self, data: dict[str, Any]) -> None:
        self.ref = _arrays(data.get("ref", {}))
        for part, values in data.get("spread", {}).items():
            self.spread[part].extend(values)


@dataclass(eq=False)  # holds arrays: entries are compared by identity, never by value
class Known:
    look: Look
    count: int = 1
    wearers: int = 1  # how many people wearing it have been in view at once


class Gallery:
    """Looks of people seen at the same time as the player: certainly not the player."""

    def __init__(self) -> None:
        self.entries: list[Known] = []

    def see(self, looks: list[Look]) -> None:
        """Everyone else in one sample."""
        matched: dict[int, int] = {}
        for look in looks:
            if "torso" not in look:
                continue
            found = next((e for e in self.entries if same_look(e.look, look)), None)
            if found is None:
                if len(self.entries) >= GALLERY_MAX:
                    self.entries.remove(min(self.entries, key=lambda e: e.count))
                found = Known(dict(look), 0)
                self.entries.append(found)
            weight = max(0.05, 1 / (found.count + 1))
            merged = look | found.look
            for part in set(found.look) & set(look):
                merged[part] = found.look[part] + weight * (look[part] - found.look[part])
            found.look = merged
            found.count += 1
            matched[id(found)] = matched.get(id(found), 0) + 1
        for entry in self.entries:
            entry.wearers = max(entry.wearers, matched.get(id(entry), 0))

    def forget(self, look: Look) -> None:
        """The player just clicked wears this: it is not somebody else's."""
        self.entries = [e for e in self.entries if not same_look(e.look, look)]

    def rivals(self, elsewhere: list[Look]) -> list[Look]:
        """Looks someone here could be mistaken for, given who is visibly ``elsewhere``."""
        return [
            e.look
            for e in self.entries
            if e.count >= MIN_SEEN and sum(same_look(e.look, a) for a in elsewhere) < e.wearers
        ]

    def to_list(self) -> list[list]:
        return [[_plain(e.look), e.count, e.wearers] for e in self.entries]

    def load(self, data: list[list]) -> None:
        self.entries = [Known(_arrays(look), count, wearers) for look, count, wearers in data]
