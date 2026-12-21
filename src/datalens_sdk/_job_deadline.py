"""Single monotonic clock for preparation, uploads, RPCs and polling."""

import time


def remaining(deadline: float) -> float:
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError("Lakehouse Job deadline exceeded")
    return seconds
