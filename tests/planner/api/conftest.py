from collections.abc import Iterator
from dataclasses import dataclass, field

import pytest
from django.core.cache import caches

from planner import composition
from planner.application.locations import LocationResolver
from planner.application.plan_route import PlanRoute, PlanSettings
from planner.domain.models import Coordinate, Place, Station
from tests.planner.application.fakes import (
    CHICAGO,
    TEST_USA,
    CountingBudget,
    FakeGeocoder,
    FakePlaces,
    FakeRoutingProvider,
    FixedStations,
    MemoryGeocodeCache,
    MemoryPlanCache,
)
from tests.planner.domain.factories import make_station

WEST = Place("Westville", "KS", Coordinate(40.0, -100.0))
EAST = Place("Eastville", "IN", Coordinate(40.0, -87.6))
# A straight road along latitude 40: ~656 miles, so one purchase is needed.
ROAD = [[-100.0 + 0.01 * step, 40.0] for step in range(1241)]
STATIONS = [
    make_station(1, "4.000", lat=40.0, lng=-98.0),
    make_station(2, "3.199", lat=40.0, lng=-96.0),
    make_station(3, "5.000", lat=40.0, lng=-94.0),
]
QUERY = {"start": "Westville, KS", "finish": "Eastville, IN"}
URL = "/api/v1/route-plan/"
MAP_URL = "/api/v1/route-plan/map/"


@dataclass
class Planner:
    """The use case the views run, built on in-memory fakes; change a part, then `install()`."""

    monkeypatch: pytest.MonkeyPatch
    provider: FakeRoutingProvider = field(default_factory=lambda: FakeRoutingProvider(ROAD))
    geocoder: FakeGeocoder | None = None
    places: list[Place] = field(default_factory=lambda: [WEST, EAST, CHICAGO])
    stations: list[Station] = field(default_factory=lambda: list(STATIONS))
    directions_budget: CountingBudget = field(default_factory=CountingBudget)
    geocode_budget: CountingBudget = field(default_factory=CountingBudget)
    cache: MemoryPlanCache = field(default_factory=MemoryPlanCache)

    def install(self) -> PlanRoute:
        resolver = LocationResolver(
            FakePlaces(*self.places),
            TEST_USA,
            self.geocoder,
            MemoryGeocodeCache(),
            self.geocode_budget,
        )
        use_case = PlanRoute(
            resolver=resolver,
            stations=FixedStations(self.stations),
            provider=self.provider,
            plan_cache=self.cache,
            directions_budget=self.directions_budget,
            settings=PlanSettings(corridor_miles=5),
        )
        self.monkeypatch.setattr(composition, "plan_route", lambda: use_case)
        return use_case


@pytest.fixture
def planner(monkeypatch: pytest.MonkeyPatch) -> Planner:
    planner = Planner(monkeypatch)
    planner.install()
    return planner


@pytest.fixture(autouse=True)
def fresh_throttles() -> Iterator[None]:
    caches["throttles"].clear()
    yield
    caches["throttles"].clear()
