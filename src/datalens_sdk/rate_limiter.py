from __future__ import annotations

from dataclasses import dataclass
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


@dataclass(slots=True)
class _Admission:
    deadline: float
    not_before: float
    reserve: float
    queued: bool = False

    def allows(self, start: float) -> bool:
        # An immediate first render can use an explicitly short user timeout.
        return start < self.deadline and (not self.queued or self.deadline - start >= self.reserve)


class RateLimiter:
    """Space RPC attempts across all threads and clients sharing this instance.

    The first attempt starts immediately. Server quota headers can delay later
    attempts beyond the minimum interval of 1 / max_rps seconds. Quota estimates
    conservatively count overlapping attempts in case the server reordered them.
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
        # Snapshot the number of earlier unresolved sends at each dispatch.
        self._in_flight: dict[int, int] = {}
        # Keyed by the last start allowed before each reset, independent of response order.
        self._windows: dict[int, float] = {}

    def _wait(self, admission: _Admission) -> bool:
        """Wait before authentication, without reserving a slot."""
        while True:
            with self._lock:
                now = time.perf_counter()
                start = max(now, self._next_start, admission.not_before)
                if start > now:
                    admission.queued = True
                if not admission.allows(start):
                    return False
                if start == now:
                    return True
            # A concurrent response can extend the wait while we sleep.
            time.sleep(start - now)

    def _try_acquire(self, admission: _Admission) -> tuple[int, float] | None:
        """Claim a slot only if the authenticated request can be sent now."""
        with self._lock:
            now = time.perf_counter()
            if now < self._next_start:
                admission.queued = True
                return None
            if not admission.allows(now):
                return None
            self._sequence += 1
            self._in_flight[self._sequence] = len(self._in_flight)
            reset = self._windows.pop(self._sequence, 0.0)
            self._next_start = max(now + self._interval, reset)
            return self._sequence, admission.deadline - now

    def _finish(self, sequence: int) -> None:
        """Release tracking after a failed send without refunding its slot."""
        with self._lock:
            self._in_flight.pop(sequence, None)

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
            earlier = self._in_flight.pop(sequence, None)
            if status_code == HTTPStatus.TOO_MANY_REQUESTS:
                # A screenshot's 200 response may later reveal a 429 in its body.
                self._next_start = max(self._next_start, retry_at or 0.0, received_at + (reset or 0.0))
                return

            remaining = headers.get("RateLimit-Remaining", "").strip()
            if earlier is None or not reset or not remaining.isascii() or not remaining.isdecimal():
                return
            # A count larger than the sequence counter can realistically reach is irrelevant.
            if len(remaining) > 20:
                return
            # Earlier sends still pending at dispatch may have reached the server
            # later. Later starts already count against the sequence threshold.
            last = sequence + int(remaining) - earlier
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
