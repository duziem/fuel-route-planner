"""Upstream call budgets kept in the `counters` cache, shared by every thread and, with Redis,
every process.

The minute limit holds for every rolling 60 seconds, not only for clock minutes: calls are
counted in 10-second buckets, and a call is admitted only while its bucket and the six before
it (which together cover any 60-second span ending now) hold no more than the limit. This holds
as long as callers' clocks agree to within a bucket; across hosts, clock skew can let a few
extra calls through, which the margin below the provider quota absorbs. The day limit
is a UTC day. Counters only move by atomic increments; a refused call gives its count back, so
refusals never use up the budget. If the counter store cannot be reached, calls are refused: the
provider quota is shared and cannot be watched without it.
"""

import logging
import math
import time
from collections.abc import Callable

from django.core.cache import BaseCache

from planner.application.errors import UpstreamUnavailableError
from planner.infrastructure.cache import CACHE_BACKEND_ERRORS

logger = logging.getLogger(__name__)

_BUCKET_SECONDS = 10
_EARLIER_BUCKETS = 6
# Long enough for a bucket to be read for as long as it is inside the window.
_BUCKET_KEY_TTL = (_EARLIER_BUCKETS + 3) * _BUCKET_SECONDS
_DAY = 86_400
_DAY_KEY_TTL = 2 * _DAY


class CacheUpstreamBudget:
    def __init__(
        self,
        name: str,
        per_minute: int,
        per_day: int,
        cache: BaseCache,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.name = name
        self._per_minute = per_minute
        self._per_day = per_day
        self._cache = cache
        self._clock = clock

    def acquire(self) -> None:
        now = self._clock()
        bucket = int(now // _BUCKET_SECONDS)
        day = int(now // _DAY)
        bucket_key = self._key("bucket", bucket)
        day_key = self._key("day", day)
        earlier_keys = [
            self._key("bucket", bucket - back) for back in range(_EARLIER_BUCKETS, 0, -1)
        ]
        # The next bucket is read too: a caller just past a boundary may have counted itself
        # there before this one did. Counting first, then reading, means that of two racing
        # callers the one counting last always sees the other.
        next_key = self._key("bucket", bucket + 1)
        try:
            used = self._spend(bucket_key, _BUCKET_KEY_TTL)
            stored = self._cache.get_many([*earlier_keys, next_key])
            earlier = [int(stored.get(key, 0)) for key in earlier_keys]
            if sum(earlier) + used + int(stored.get(next_key, 0)) > self._per_minute:
                self._cache.decr(bucket_key)
                self._refuse("minute", self._seconds_until_admitted([*earlier, used - 1], now))
            if self._spend(day_key, _DAY_KEY_TTL) > self._per_day:
                self._cache.decr(day_key)
                self._cache.decr(bucket_key)
                self._refuse("day", math.ceil((day + 1) * _DAY - now))
        except CACHE_BACKEND_ERRORS as error:
            logger.error(  # noqa: TRY400 - the error type is enough; the store's trace is noise
                "event=budget_store_unavailable budget=%s error=%s", self.name, type(error).__name__
            )
            raise UpstreamUnavailableError(self.name) from error

    def _seconds_until_admitted(self, counts: list[int], now: float) -> int:
        """`counts` runs from the oldest bucket in the window to the current one. The oldest
        leaves the window at the next bucket boundary, the next one a bucket later, and so on;
        a call fits once the buckets still inside hold fewer than the limit."""
        to_boundary = _BUCKET_SECONDS - now % _BUCKET_SECONDS
        dropped = 0
        # Ends by the last bucket at the latest: with every bucket gone the sum is 0.
        while sum(counts[dropped + 1 :]) >= self._per_minute:
            dropped += 1
        return max(1, math.ceil(to_boundary + dropped * _BUCKET_SECONDS))

    def _key(self, window: str, number: int) -> str:
        return f"budget:{self.name}:{window}:{number}"

    def _spend(self, key: str, ttl: int) -> int:
        # add() is a no-op when the key exists; incr() then raises only if the key expired in
        # between, and a second add() recreates it.
        self._cache.add(key, 0, ttl)
        try:
            return self._cache.incr(key)
        except ValueError:
            self._cache.add(key, 0, ttl)
            return self._cache.incr(key)

    def _refuse(self, window: str, retry_after: int) -> None:
        logger.warning("event=budget_exhausted budget=%s window=%s", self.name, window)
        raise UpstreamUnavailableError(self.name, retry_after=retry_after)
