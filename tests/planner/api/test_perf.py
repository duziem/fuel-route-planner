"""Latency budgets for whole requests on the real station data, routes answered instantly from
a recorded geometry, so only local work is timed."""

import statistics
import time
from collections.abc import Callable

import pytest
from django.core.cache import caches
from django.test import Client

from .conftest import URL
from .test_end_to_end import RecordedRoutes, recorded, reference_data  # noqa: F401 - fixtures

pytestmark = pytest.mark.perf

RUNS = 7
UNCACHED_BUDGET_MS = 150.0
CACHED_BUDGET_MS = 20.0
QUERY = {"start": "New York, NY", "finish": "Los Angeles, CA"}


def median_ms(request: Callable[[], None], before: Callable[[], None] = lambda: None) -> float:
    timings = []
    for _ in range(RUNS):
        before()
        started = time.perf_counter()
        request()
        timings.append((time.perf_counter() - started) * 1000)
    return statistics.median(timings)


def get(client: Client) -> None:
    assert client.get(URL, QUERY).status_code == 200


def test_an_uncached_cross_country_request_is_fast(
    client: Client,
    recorded: RecordedRoutes,  # noqa: F811 - fixture
) -> None:
    get(client)  # warms the station index and the place lookup
    elapsed = median_ms(lambda: get(client), before=caches["default"].clear)
    assert elapsed <= UNCACHED_BUDGET_MS, elapsed


def test_a_cached_cross_country_request_is_fast(
    client: Client,
    recorded: RecordedRoutes,  # noqa: F811 - fixture
) -> None:
    get(client)
    elapsed = median_ms(lambda: get(client))
    assert elapsed <= CACHED_BUDGET_MS, elapsed
