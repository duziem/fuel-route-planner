"""One deadline covers every external call of a request, through the real adapters."""

import json
import time
from collections.abc import Callable

import pytest

from planner.application.errors import UpstreamTimeoutError
from planner.application.locations import LocationResolver
from planner.application.plan_route import PlanRoute, PlanSettings, PlanTrace
from planner.infrastructure.geocoding.pelias import PeliasGeocoder
from planner.infrastructure.routing.ors import OrsRoutingProvider
from planner.infrastructure.upstream import UpstreamClient
from tests.planner.application.fakes import (
    TEST_USA,
    CountingBudget,
    FakePlaces,
    FixedStations,
    MemoryGeocodeCache,
    MemoryPlanCache,
)
from tests.planner.infrastructure.fakes import FakeResponse, FakeTransport, hang
from tests.planner.infrastructure.routing.conftest import fixture_bytes

DEADLINE = 1.0
SLOW_ANSWER = 0.15  # before each of two reads: ~0.3 s per answer


def slow_search(lng: float, lat: float) -> Callable[[], FakeResponse]:
    body = json.loads(fixture_bytes("pelias/search_address.json"))
    body["features"][0]["geometry"]["coordinates"] = [lng, lat]
    answer = json.dumps(body).encode()
    return lambda: FakeResponse(chunks=(answer,), chunk_delay=SLOW_ANSWER)


def test_two_slow_geocodes_leave_the_route_only_the_rest_of_the_time() -> None:
    geocoder = PeliasGeocoder(
        UpstreamClient(
            "pelias", FakeTransport(slow_search(-87.6359, 41.8789), slow_search(-89.65, 39.80))
        ),
        "https://p.test",
        "k",
        0.5,
    )
    router = OrsRoutingProvider(
        UpstreamClient("openrouteservice", FakeTransport(hang(10))), "https://o.test", "k", 5000
    )
    use_case = PlanRoute(
        resolver=LocationResolver(
            FakePlaces(), TEST_USA, geocoder, MemoryGeocodeCache(), CountingBudget()
        ),
        stations=FixedStations([]),
        provider=router,
        plan_cache=MemoryPlanCache(),
        directions_budget=CountingBudget(),
        settings=PlanSettings(corridor_miles=5),
        deadline_seconds=DEADLINE,
    )
    trace = PlanTrace()
    started = time.monotonic()
    with pytest.raises(UpstreamTimeoutError):
        use_case.execute("233 S Wacker Dr, Chicago, IL", "1 Main St, Springfield, IL", trace)
    elapsed = time.monotonic() - started
    assert trace.logical_calls == 3
    assert DEADLINE - 0.05 <= elapsed < DEADLINE + 0.3
