"""Interfaces the use cases depend on; infrastructure provides the implementations."""

from dataclasses import dataclass
from typing import Protocol

from planner.application.deadline import Deadline
from planner.domain.corridor import StationIndex
from planner.domain.errors import (
    LocationNotRoutableError,
    NoFeasiblePlanError,
    RouteNotFoundError,
    RouteTooLongError,
    SameLocationError,
)
from planner.domain.geo import FloatArray
from planner.domain.models import Coordinate, FuelPlan, Place, Route

# Coordinates are rounded to 4 decimals (~11 m) for the plan key and the routing call alike.
_KEY_DECIMALS = 4


class PlaceLookup(Protocol):
    def find(self, name: str, state: str) -> Place | None:
        """The place a typed name refers to in a state (two-letter code), if known offline."""


@dataclass(frozen=True, slots=True)
class StationDataset:
    index: StationIndex
    checksum: str  # identifies the loaded stations; changes whenever any station changes

    @property
    def station_count(self) -> int:
        return len(self.index)


class StationIndexSource(Protocol):
    def get(self) -> StationDataset:
        """The loaded stations. Raises ServiceNotReadyError while none are available."""


@dataclass(frozen=True, slots=True)
class RoutingProfile:
    """What a routing provider is asked for; part of every plan key."""

    provider: str
    profile: str
    avoid: tuple[str, ...]
    snap_radius_metres: int


@dataclass(frozen=True, slots=True)
class RouteResult:
    route: Route
    provider_distance_metres: float  # logged only; geometry miles are the distance used
    duration_seconds: float


class RoutingProvider(Protocol):
    @property
    def profile(self) -> RoutingProfile: ...

    def route(self, start: Coordinate, finish: Coordinate, deadline: Deadline) -> RouteResult:
        """The driving route between two points.

        Raises RouteNotFoundError, RouteTooLongError, LocationNotRoutableError,
        SameLocationError (zero length after snapping), UpstreamError, UpstreamTimeoutError or
        UpstreamUnavailableError.
        """
        ...


class Geocoder(Protocol):
    def geocode(self, text: str, state: str | None, deadline: Deadline) -> Place:
        """The US place free text refers to; `state` is a two-letter code the user typed, which
        the result must match. Raises LocationNotFoundError, GeocoderUnavailableError, or
        UpstreamUnavailableError when the provider rejects the key or rate-limits us."""
        ...


class UpstreamBudget(Protocol):
    def acquire(self) -> None:
        """Count one external call. Raises UpstreamUnavailableError when the budget is spent."""


def _rounded(coordinate: Coordinate) -> Coordinate:
    # Adding 0.0 turns -0.0 into 0.0 so both spell the same key.
    return Coordinate(
        round(coordinate.lat, _KEY_DECIMALS) + 0.0, round(coordinate.lng, _KEY_DECIMALS) + 0.0
    )


@dataclass(frozen=True, slots=True)
class PlanKey:
    """Everything a computed plan depends on. The ends are rounded on construction, and the
    provider is called with these rounded ends, so a cached plan is a pure function of its key."""

    routing: RoutingProfile
    start: Coordinate
    finish: Coordinate
    dataset_checksum: str
    settings_fingerprint: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "start", _rounded(self.start))
        object.__setattr__(self, "finish", _rounded(self.finish))


@dataclass(frozen=True, eq=False)
class ComputedPlan:
    """The part of a response that depends only on the plan key."""

    line: FloatArray  # simplified [lon, lat] route for the map
    distance_miles: float
    duration_seconds: float
    fuel_plan: FuelPlan


# Outcomes fully determined by the plan key, so they are cached like plans.
type CacheableFailure = (
    RouteNotFoundError
    | RouteTooLongError
    | LocationNotRoutableError
    | SameLocationError
    | NoFeasiblePlanError
)


class PlanCache(Protocol):
    def get(self, key: PlanKey) -> ComputedPlan | None:
        """The cached plan, or None on a miss. Re-raises a cached failure."""

    def store(self, key: PlanKey, plan: ComputedPlan) -> None: ...

    def store_failure(self, key: PlanKey, failure: CacheableFailure) -> None: ...


class GeocodeCache(Protocol):
    def get(self, text: str, state: str | None) -> Place | None:
        """The cached place, or None on a miss. Raises LocationNotFoundError for a cached
        no-match."""

    def store(self, text: str, state: str | None, place: Place) -> None: ...

    def store_miss(self, text: str, state: str | None) -> None: ...
