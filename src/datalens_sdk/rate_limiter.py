from __future__ import annotations

from http import HTTPStatus
import math
import re
from threading import Lock
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import httpx


_MAX_WINDOWS = 32


def _reset_seconds(value: str) -> float | None:
    value = value.strip()
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        return None
    seconds = float(value)
    return seconds if math.isfinite(seconds) else None


class RateLimiter:
    """Space RPC attempts across all threads and clients sharing this instance.

    The first attempt starts immediately. Server quota headers can delay later
    attempts beyond the minimum interval of 1 / max_rps seconds.
    """

    def __init__(self, *, max_rps: float) -> None:
        if isinstance(max_rps, bool) or not isinstance(max_rps, (int, float)) or max_rps <= 0:
            raise ValueError("max_rps must be a finite positive number")
        self._interval = 1 / max_rps
        if not math.isfinite(self._interval) or self._interval <= 0:
            raise ValueError("max_rps must be a finite positive number")
        self._lock = Lock()
        self._sequence = 0
        self._next_start = 0.0
        # Keyed by the last start allowed before each reset, independent of response order.
        self._windows: dict[int, float] = {}

    def _acquire(self, *, deadline: float, not_before: float, reserve: float) -> int | None:
        queued = False
        while True:
            with self._lock:
                now = time.perf_counter()
                start = max(now, self._next_start, not_before)
                queued = queued or start > now
                if start >= deadline or (queued and deadline - start < reserve):
                    return None
                if start == now:
                    self._sequence += 1
                    reset = self._windows.pop(self._sequence, 0.0)
                    self._next_start = max(now + self._interval, reset)
                    return self._sequence
            # A concurrent response can extend the wait while we sleep.
            time.sleep(start - now)

    def _observe(
        self,
        *,
        sequence: int,
        status_code: int,
        headers: httpx.Headers,
        received_at: float,
        retry_at: float | None,
    ) -> None:
        reset = _reset_seconds(headers.get("RateLimit-Reset", ""))
        with self._lock:
            if status_code == HTTPStatus.TOO_MANY_REQUESTS:
                self._next_start = max(self._next_start, retry_at or 0.0, received_at + (reset or 0.0))
                return

            remaining = headers.get("RateLimit-Remaining", "").strip()
            if not reset or not remaining.isascii() or not remaining.isdecimal():
                return
            # Count attempts that started while this response was in flight.
            # A count larger than the sequence counter can realistically reach is irrelevant.
            if len(remaining) > 20:
                return
            last = sequence + int(remaining)
            until = received_at + reset
            if last <= self._sequence:
                self._next_start = max(self._next_start, until)
                return
            self._windows[last] = max(until, self._windows.get(last, 0.0))
            if len(self._windows) > _MAX_WINDOWS:
                # Bound state even when each response advertises a different window.
                now = time.perf_counter()
                self._windows = {key: end for key, end in self._windows.items() if end > now}
                if len(self._windows) > _MAX_WINDOWS:
                    self._windows = {min(self._windows): max(self._windows.values())}
