"""Distance and speed from a noisy position stream (causal, so live and saved results match).

Method: (1) a median of the last 0.25 s of positions (never fewer than 3) removes
single-frame spikes;
(2) distance is added only when that smoothed position has moved more than a 0.15 m
deadband from the last counted point, so keypoint jitter while standing adds (nearly)
nothing; (3) a gap, an airborne frame or a physically impossible step (faster than 8 m/s
plus 0.5 m) ends the segment, and nothing is counted across it. The result therefore
under-counts: small shuffles inside the deadband, movement during gaps or jumps, and the
tips of very sharp turns (about 10% for instant reversals at 4 m/s) are lost.

Counted: movement between consecutive samples in which the owner is tracked and on the floor.
Not counted: anything during a gap (not seen, not confirmed, waiting for a click, ends
changing), anything while flagged airborne, and the step across each such break. So the figure
is usually below the movement in the video, by more when less is tracked: read it, and compare
matches, only with the tracked share in view.
"""

from collections import deque

import numpy as np

WINDOW_S = 0.25
MIN_SAMPLES = 3
SPEED_WINDOW_S = 0.5
DEADBAND_M = 0.15
MAX_SPEED_MPS = 8.0
JUMP_SLACK_M = 0.5


class Odometer:
    def __init__(self) -> None:
        self.distance_m = 0.0
        self.speed_mps: float | None = None
        self._reset()

    def _reset(self) -> None:
        self._window: deque[tuple[float, np.ndarray]] = deque()
        self._smoothed: deque[tuple[float, np.ndarray]] = deque()
        self._anchor: np.ndarray | None = None
        self._last: tuple[float, np.ndarray] | None = None
        self.speed_mps = None

    def add(self, t: float, xy: tuple[float, float] | None) -> None:
        """Feed one sample; ``xy`` is None for a gap or an airborne frame."""
        if xy is None:
            self._reset()
            return
        position = np.array(xy, dtype=float)
        if self._last is not None:
            step = np.linalg.norm(position - self._last[1])
            if step > MAX_SPEED_MPS * (t - self._last[0]) + JUMP_SLACK_M:
                self._reset()
        self._last = (t, position)
        self._window.append((t, position))
        while len(self._window) > MIN_SAMPLES and t - self._window[0][0] > WINDOW_S + 1e-6:
            self._window.popleft()
        smoothed = np.median([p for _, p in self._window], axis=0)
        if self._anchor is None:
            self._anchor = smoothed
        else:
            moved = float(np.linalg.norm(smoothed - self._anchor))
            if moved > DEADBAND_M:
                self.distance_m += moved
                self._anchor = smoothed
        self._smoothed.append((t, smoothed))
        while len(self._smoothed) > 2 and t - self._smoothed[1][0] >= SPEED_WINDOW_S - 1e-6:
            self._smoothed.popleft()
        t0, p0 = self._smoothed[0]
        if t > t0:
            travelled = float(np.linalg.norm(smoothed - p0))
            self.speed_mps = travelled / (t - t0) if travelled > DEADBAND_M else 0.0
