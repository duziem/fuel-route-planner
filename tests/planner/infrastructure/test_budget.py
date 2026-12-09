import threading
from typing import Any

import pytest
import redis.exceptions
from django.conf import settings
from django.core.cache import BaseCache
from django.core.cache.backends.locmem import LocMemCache

from planner.application.errors import UpstreamUnavailableError
from planner.infrastructure.budget import CacheUpstreamBudget

DAY = 86_400
# 2026-12-09 00:00:00 UTC
MIDNIGHT = 1_796_774_400.0


class Clock:
    def __init__(self, now: float = MIDNIGHT) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


_caches = 0


def fresh_cache(max_entries: int = 10_000) -> LocMemCache:
    global _caches  # noqa: PLW0603 - a unique store per test
    _caches += 1
    return LocMemCache(f"budget-test-{_caches}", {"OPTIONS": {"MAX_ENTRIES": max_entries}})


def budget(
    cache: BaseCache,
    clock: Clock,
    per_minute: int = 3,
    per_day: int = 100,
    name: str = "directions",
) -> CacheUpstreamBudget:
    return CacheUpstreamBudget(name, per_minute, per_day, cache, clock=clock)


def granted(target: CacheUpstreamBudget, attempts: int) -> int:
    count = 0
    for _ in range(attempts):
        try:
            target.acquire()
        except UpstreamUnavailableError:
            continue
        count += 1
    return count


def test_the_per_minute_limit_refuses_with_a_retry_hint() -> None:
    clock = Clock(MIDNIGHT + 25)
    directions = budget(fresh_cache(), clock)
    assert granted(directions, 3) == 3
    with pytest.raises(UpstreamUnavailableError) as raised:
        directions.acquire()
    assert raised.value.service == "directions"
    # The calls sit in the 20-30 s bucket, which leaves the window at 90 s.
    assert raised.value.retry_after == 65


def test_no_rolling_sixty_seconds_ever_holds_more_than_the_limit() -> None:
    """A burst just before a minute boundary followed by greedy callers: the case a fixed or
    weighted minute window lets through at nearly twice the limit."""
    clock = Clock(MIDNIGHT + 59.5)
    directions = budget(fresh_cache(), clock, per_minute=35, per_day=100_000)
    admitted: list[float] = []
    for step in range(0, 6000):
        clock.now = MIDNIGHT + 59.5 + step * 0.1
        for _ in range(40 if step == 0 else 1):
            try:
                directions.acquire()
            except UpstreamUnavailableError:
                continue
            admitted.append(clock.now)
    assert len(admitted) > 35 * 5
    for start in admitted:
        assert sum(start <= t < start + 60 for t in admitted) <= 35


def test_the_retry_hint_is_exactly_when_a_call_is_admitted_again() -> None:
    clock = Clock(MIDNIGHT + 3)
    directions = budget(fresh_cache(), clock, per_minute=10, per_day=100_000)
    for offset in (3, 14, 26, 41, 59):
        clock.now = MIDNIGHT + offset
        granted(directions, 2)
    clock.now = MIDNIGHT + 62.5
    with pytest.raises(UpstreamUnavailableError) as raised:
        directions.acquire()
    hint = raised.value.retry_after
    assert hint is not None
    clock.now = MIDNIGHT + 62.5 + hint - 1
    with pytest.raises(UpstreamUnavailableError):
        directions.acquire()
    clock.now = MIDNIGHT + 62.5 + hint
    directions.acquire()


def test_the_retry_hint_when_the_newest_bucket_alone_is_full() -> None:
    clock = Clock(MIDNIGHT + 20)
    directions = budget(fresh_cache(), clock, per_minute=1)
    directions.acquire()
    with pytest.raises(UpstreamUnavailableError) as raised:
        directions.acquire()
    assert raised.value.retry_after == 70


def test_refused_calls_do_not_use_the_budget() -> None:
    clock = Clock(MIDNIGHT + 1)
    directions = budget(fresh_cache(), clock, per_minute=2)
    assert granted(directions, 50) == 2
    clock.now = MIDNIGHT + 75
    assert granted(directions, 50) == 2


def test_the_daily_limit_refuses_until_utc_midnight() -> None:
    clock = Clock(MIDNIGHT + DAY - 3600)
    directions = budget(fresh_cache(), clock, per_minute=100, per_day=5)
    assert granted(directions, 5) == 5
    with pytest.raises(UpstreamUnavailableError) as raised:
        directions.acquire()
    assert raised.value.retry_after == 3600
    clock.now = MIDNIGHT + DAY + 120
    assert granted(directions, 5) == 5


def test_a_day_refusal_gives_back_the_minute_slot() -> None:
    clock = Clock(MIDNIGHT + 10)
    cache = fresh_cache()
    directions = budget(cache, clock, per_minute=3, per_day=2)
    assert granted(directions, 3) == 2
    assert granted(budget(cache, clock, per_minute=3, per_day=1000), 3) == 1


def test_budgets_with_different_names_are_independent() -> None:
    clock = Clock()
    cache = fresh_cache()
    assert granted(budget(cache, clock, name="directions"), 5) == 3
    assert granted(budget(cache, clock, name="geocoding"), 5) == 3


def test_concurrent_callers_never_exceed_the_limit() -> None:
    clock = Clock(MIDNIGHT + 5)
    cache = fresh_cache()
    directions = budget(cache, clock, per_minute=25, per_day=1000)
    results: list[int] = []
    start = threading.Barrier(16)

    def call() -> None:
        start.wait()
        results.append(granted(directions, 10))

    threads = [threading.Thread(target=call) for _ in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert 0 < sum(results) <= 25


def test_callers_racing_across_a_bucket_boundary_see_each_other() -> None:
    """A reads the clock just before a boundary and is paused; B, just after it, counts itself
    while A has not. Whoever counts last must see the other, so only one is admitted."""
    cache = fresh_cache()
    filler = budget(cache, Clock(MIDNIGHT + 9.9))
    assert granted(filler, 2) == 2
    b_admitted: list[bool] = []
    late = budget(cache, Clock(MIDNIGHT + 10.0))

    def paused_clock() -> float:
        b_admitted.append(granted(late, 1) == 1)
        return MIDNIGHT + 9.999

    early = CacheUpstreamBudget("directions", 3, 100, cache, clock=paused_clock)
    a_admitted = granted(early, 1) == 1
    assert [a_admitted, *b_admitted].count(True) == 1


class BrokenCache(BaseCache):
    def __init__(self) -> None:
        super().__init__({})

    def get(self, *args: Any, **kwargs: Any) -> Any:
        raise redis.exceptions.ConnectionError("down")

    def add(self, *args: Any, **kwargs: Any) -> bool:
        raise redis.exceptions.ConnectionError("down")


def test_an_unreachable_counter_store_refuses_calls(caplog: pytest.LogCaptureFixture) -> None:
    with pytest.raises(UpstreamUnavailableError):
        budget(BrokenCache(), Clock()).acquire()
    assert "event=budget_store_unavailable" in caplog.text


def test_a_counter_expiring_between_add_and_incr_is_recreated() -> None:
    cache = fresh_cache()
    original_add = cache.add
    calls = {"n": 0}

    def add_then_expire(key: str, value: Any, timeout: Any = None, version: Any = None) -> bool:
        added = original_add(key, value, timeout)
        calls["n"] += 1
        if calls["n"] == 1:
            cache.delete(key)
        return added

    cache.add = add_then_expire  # type: ignore[method-assign]
    budget(cache, Clock()).acquire()
    assert granted(budget(cache, Clock(), per_minute=3), 5) == 2


def test_daily_counters_survive_heavy_traffic_in_the_counters_store() -> None:
    """Only budgets live in the counters store. Worst case for culling, which drops the least
    recently used third: one budget calls in every 10-second bucket while the other calls once
    a day, so its daily counter is the oldest key all day."""
    options = settings.CACHES["counters"]["OPTIONS"]
    cache = fresh_cache(options["MAX_ENTRIES"])
    clock = Clock()
    busy = budget(cache, clock, per_minute=10, per_day=100_000, name="directions")
    quiet = budget(cache, clock, per_minute=10, per_day=100_000, name="geocoding")
    culls = 0
    for day in range(4):
        clock.now = MIDNIGHT + day * DAY
        quiet.acquire()
        for bucket in range(8640):
            clock.now = MIDNIGHT + day * DAY + bucket * 10
            before = len(cache._cache)  # type: ignore[attr-defined]
            busy.acquire()
            culls += len(cache._cache) < before  # type: ignore[attr-defined]
        assert cache.get(f"budget:geocoding:day:{int(clock.now // DAY)}") == 1
        assert cache.get(f"budget:directions:day:{int(clock.now // DAY)}") == 8640
    assert culls > 0
