"""In-memory implementations of the application ports, for use case tests without I/O."""

from collections.abc import Callable
from dataclasses import dataclass, field

from planner.application.deadline import Deadline
from planner.application.errors import UpstreamUnavailableError
from planner.application.ports import (
    CacheableFailure,
    ComputedPlan,
    PlanKey,
    RouteResult,
    RoutingProfile,
    StationDataset,
)
from planner.domain.boundary import Boundary
from planner.domain.corridor import StationIndex
from planner.domain.errors import LocationNotFoundError
from planner.domain.models import Coordinate, Place, Route, Station

# A box around the lower 48 plus one around Hawaii's Big Island: enough "USA" for unit tests.
LOWER_48 = [[[-125.0, 24.0], [-66.0, 24.0], [-66.0, 49.0], [-125.0, 49.0], [-125.0, 24.0]]]
BIG_ISLAND = [[[-156.1, 18.9], [-154.8, 18.9], [-154.8, 20.3], [-156.1, 20.3], [-156.1, 18.9]]]
TEST_USA = Boundary([LOWER_48, BIG_ISLAND])

CHICAGO = Place("Chicago", "IL", Coordinate(41.8781, -87.6298))
LOS_ANGELES = Place("Los Angeles", "CA", Coordinate(34.0522, -118.2437))


class FakePlaces:
    def __init__(self, *places: Place) -> None:
        self._places = {(p.name.casefold(), p.state): p for p in places}
        self.lookups: list[tuple[str, str]] = []

    def find(self, name: str, state: str) -> Place | None:
        self.lookups.append((name, state))
        return self._places.get((" ".join(name.split()).casefold(), state))


class FakeGeocoder:
    """Answers from a table of text -> place; unknown text is not found."""

    def __init__(self, answers: dict[str, Place] | None = None, *, fail: Exception | None = None):
        self._answers = answers or {}
        self._fail = fail
        self.calls: list[tuple[str, str | None]] = []
        self.deadlines: list[Deadline] = []

    def geocode(self, text: str, state: str | None, deadline: Deadline) -> Place:
        self.calls.append((text, state))
        self.deadlines.append(deadline)
        if self._fail is not None:
            raise self._fail
        if text not in self._answers:
            raise LocationNotFoundError
        return self._answers[text]


@dataclass
class MemoryGeocodeCache:
    places: dict[tuple[str, str | None], Place | None] = field(default_factory=dict)

    def get(self, text: str, state: str | None) -> Place | None:
        if (text, state) not in self.places:
            return None
        place = self.places[(text, state)]
        if place is None:
            raise LocationNotFoundError
        return place

    def store(self, text: str, state: str | None, place: Place) -> None:
        self.places[(text, state)] = place

    def store_miss(self, text: str, state: str | None) -> None:
        self.places[(text, state)] = None


class CountingBudget:
    def __init__(self, limit: int = 1_000, retry_after: int = 30) -> None:
        self._limit = limit
        self._retry_after = retry_after
        self.used = 0

    def acquire(self) -> None:
        if self.used >= self._limit:
            raise UpstreamUnavailableError("test", retry_after=self._retry_after)
        self.used += 1


PROFILE = RoutingProfile("fake", "driving-hgv", ("ferries",), 5000)


class FakeRoutingProvider:
    """Returns a fixed route (or raises) and records the ends it was asked for."""

    def __init__(
        self,
        points: list[list[float]] | None = None,
        *,
        duration_seconds: float = 3600.0,
        fail: Exception | None = None,
        on_call: Callable[[Deadline], None] | None = None,
    ) -> None:
        self._points = points
        self._duration = duration_seconds
        self._fail = fail
        self._on_call = on_call
        self.calls: list[tuple[Coordinate, Coordinate]] = []

    @property
    def profile(self) -> RoutingProfile:
        return PROFILE

    def route(self, start: Coordinate, finish: Coordinate, deadline: Deadline) -> RouteResult:
        self.calls.append((start, finish))
        if self._on_call is not None:
            self._on_call(deadline)
        if self._fail is not None:
            raise self._fail
        points = self._points or [[start.lng, start.lat], [finish.lng, finish.lat]]
        route = Route.from_points(points)
        return RouteResult(route, route.length_miles * 1609.344, self._duration)


class MemoryPlanCache:
    def __init__(self) -> None:
        self.plans: dict[PlanKey, ComputedPlan | CacheableFailure] = {}

    def get(self, key: PlanKey) -> ComputedPlan | None:
        entry = self.plans.get(key)
        if isinstance(entry, Exception):
            raise entry
        return entry

    def store(self, key: PlanKey, plan: ComputedPlan) -> None:
        self.plans[key] = plan

    def store_failure(self, key: PlanKey, failure: CacheableFailure) -> None:
        self.plans[key] = failure


class FixedStations:
    def __init__(self, stations: list[Station], checksum: str = "stations-v1") -> None:
        self._dataset = StationDataset(StationIndex(stations), checksum)

    def get(self) -> StationDataset:
        return self._dataset
