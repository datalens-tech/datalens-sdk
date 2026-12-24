from __future__ import annotations

from dataclasses import dataclass
from http import HTTPStatus
import math
import re
from threading import Condition, get_ident
import time
from typing import TYPE_CHECKING

from datalens_sdk.errors import DataLensConfigurationError

if TYPE_CHECKING:
    import httpx


@dataclass(frozen=True, slots=True)
class _Admission:
    deadline: float
    not_before: float = 0.0
    reserve: float = 0.0

    def allows(self, start: float) -> bool:
        return start < self.deadline and self.deadline - start >= self.reserve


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
        self._refreshing = False

    def _prepare(self, admission: _Admission, *, refreshing: bool = False) -> bool:
        """Let one thread authenticate when a slot is due, without spending it."""
        while True:
            with self._condition:
                if not refreshing and self._refreshing and self._preparing == get_ident():
                    # Each nested send would steal the slot and trigger another refresh.
                    raise DataLensConfigurationError("Credential refresh cannot reuse the same rate_limiter")
                now = time.perf_counter()
                start = max(now, self._next_start, admission.not_before)
                if not admission.allows(start):
                    return False
                if start == now:
                    # An auth provider or hook can make a nested call on the same thread.
                    if self._preparing in (None, get_ident()):
                        self._preparing = get_ident()
                        self._refreshing = refreshing
                        return True
                    if not self._condition.wait(admission.deadline - now):
                        return False
                    continue
            time.sleep(start - now)

    def _release(self) -> None:
        """Release preparation on dispatch or when auth or a hook failed."""
        with self._condition:
            if self._preparing == get_ident():
                self._preparing = None
                self._refreshing = False
                self._condition.notify_all()

    def _earliest_start(self, not_before: float) -> float:
        """Check feasibility without claiming the slot or starting authentication."""
        with self._condition:
            return max(self._next_start, not_before)

    def _acquire(self, admission: _Admission) -> float | None:
        """Atomically claim a slot at dispatch and return the remaining budget."""
        with self._condition:
            now = time.perf_counter()
            if now < self._next_start or not admission.allows(now):
                return None
            self._next_start = now + self._interval
            self._release()
            return admission.deadline - now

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
