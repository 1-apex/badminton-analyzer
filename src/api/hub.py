"""Carries states and frames from the engine thread to WebSocket clients."""

import asyncio
import threading
from collections import deque

from schemas.live import LiveFrame, RunState


class Subscriber:
    """One client's mailbox: every state is queued, only the newest frame is kept."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop
        self.wake = asyncio.Event()
        self._lock = threading.Lock()
        self._states: deque[RunState] = deque()
        self._frame: tuple[LiveFrame, bytes] | None = None

    def put_state(self, state: RunState) -> None:
        with self._lock:
            self._states.append(state)
        self._notify()

    def put_frame(self, frame: LiveFrame, jpeg: bytes) -> None:
        with self._lock:
            self._frame = (frame, jpeg)
        self._notify()

    def take(self) -> tuple[list[RunState], tuple[LiveFrame, bytes] | None]:
        with self._lock:
            states, self._states = list(self._states), deque()
            frame, self._frame = self._frame, None
        return states, frame

    def _notify(self) -> None:
        # A closed loop means the server is shutting down and nobody is left to wake.
        if not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.wake.set)
