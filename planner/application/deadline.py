"""One time limit per API request, shared by every external call the request makes."""

import math
import time
from collections.abc import Callable

from planner.domain.errors import OutOfRangeError

# Long enough for a cross-country route (~2 s) plus two fallback geocodes and one retry.
REQUEST_DEADLINE_SECONDS = 12.0


class Deadline:
    def __init__(self, seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
        if not (math.isfinite(seconds) and seconds > 0):
            raise OutOfRangeError("seconds", seconds, "a positive finite number")
        self._clock = clock
        self._ends_at = clock() + seconds

    def remaining(self) -> float:
        return max(0.0, self._ends_at - self._clock())

    @property
    def expired(self) -> bool:
        return self.remaining() <= 0.0
