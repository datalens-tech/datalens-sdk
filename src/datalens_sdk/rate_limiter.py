from __future__ import annotations

from collections.abc import Callable
from http import HTTPStatus
import math
import re
from threading import Condition, get_ident
import time
from typing import TYPE_CHECKING

from datalens_sdk.errors import DataLensConfigurationError

if TYPE_CHECKING:
    import httpx

    from datalens_sdk.http import _Admission


class RateLimiter:
    """Space RPC attempts across threads and clients sharing this instance.

    A 429 or an explicitly exhausted quota can extend the interval. A positive
    remaining count is a snapshot and does not reserve future sends.
    """

    def __init__(self, *, max_rps: float) -> None:
        if isinstance(max_rps, bool) or not isinstance(max_rps, (int, float)) or max_rps <= 0:
            raise ValueError("max_rps must be a finite positive number")
        self._interval = 1 / max_rps
        if not math.isfinite(self._interval) or self._interval <= 0:
            raise ValueError("max_rps must be a finite positive number")
        self._condition = Condition()
        self._next_start = 0.0
        self._preparing: int | None = None

    def _remaining_delay(self) -> float:
        """Snapshot the shared wait for retry planning. Dispatch checks the slot again."""
        with self._condition:
            return max(0.0, self._next_start - time.perf_counter())

    def _prepare(self, admission: _Admission) -> bool:
        """Reserve preparation for one thread. Never hold the lock across user code."""
        owner = get_ident()
        while True:
            with self._condition:
                if self._preparing == owner:
                    raise DataLensConfigurationError(
                        "Auth providers and request hooks cannot reuse the same rate_limiter"
                    )
                now = time.perf_counter()
                start = max(now, self._next_start, admission.not_before)
                if not admission.allows(start):
                    return False
                if start == now:
                    if self._preparing is None:
                        self._preparing = owner
                        return True
                    if not self._condition.wait(admission.latest_start - now):
                        return False
                    continue
            time.sleep(start - now)

    def _release(self) -> None:
        """Release before network I/O or on a pre-dispatch failure."""
        with self._condition:
            if self._preparing == get_ident():
                self._preparing = None
                self._condition.notify_all()

    def _acquire(self, admission: _Admission, refresh: Callable[[], None]) -> float | None:
        """A response already in flight can extend the pause during preparation."""
        needs_refresh = False
        while True:
            with self._condition:
                now = time.perf_counter()
                start = max(now, self._next_start)
                if not admission.allows(start):
                    return None
                if start == now and not needs_refresh:
                    self._next_start = now + self._interval
                    self._release()
                    return admission.deadline - now
            if start > now:
                time.sleep(start - now)
                needs_refresh = True
            else:
                refresh()
                needs_refresh = False

    def _observe(
        self,
        *,
        status_code: int,
        headers: httpx.Headers,
        received_at: float,
        retry_after: float | None,
    ) -> None:
        limited = status_code == HTTPStatus.TOO_MANY_REQUESTS
        if not limited and not re.fullmatch("0+", headers.get("RateLimit-Remaining", "").strip()):
            return
        delay = (retry_after or 0.0) if limited else 0.0
        reset = headers.get("RateLimit-Reset", "").strip()
        if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", reset) and math.isfinite(seconds := float(reset)):
            delay = max(delay, seconds)
        if delay > 0:
            with self._condition:
                self._next_start = max(self._next_start, received_at + delay)
