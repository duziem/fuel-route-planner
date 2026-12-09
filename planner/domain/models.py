"""Value objects shared across the domain."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Self

import numpy as np

from planner.domain import geo
from planner.domain.constants import HUNDREDTHS_PER_MILE
from planner.domain.errors import DegenerateRouteError, OutOfRangeError, SameLocationError

_MIN_ROUTE_POINTS = 2


def to_hundredths(miles: float) -> int:
    """Miles as the integer hundredths the optimizer works in."""
    return round(miles * HUNDREDTHS_PER_MILE)


@dataclass(frozen=True, slots=True)
class Coordinate:
    lat: float
    lng: float

    def __post_init__(self) -> None:
        # Written so NaN fails the checks as well.
        if not abs(self.lat) <= geo.MAX_LATITUDE:
            raise OutOfRangeError("lat", self.lat, "between -90 and 90")
        if not abs(self.lng) <= geo.MAX_LONGITUDE:
            raise OutOfRangeError("lng", self.lng, "between -180 and 180")

    def distance_miles(self, other: Coordinate) -> float:
        here = np.array([self.lng, self.lat])
        there = np.array([other.lng, other.lat])
        return float(geo.haversine_miles(here, there))


@dataclass(frozen=True, slots=True)
class Place:
    """A named US place resolved offline: display name, state code and location."""

    name: str
    state: str
    location: Coordinate


@dataclass(frozen=True, slots=True)
class Station:
    id: int
    name: str
    address: str
    city: str
    state: str
    location: Coordinate
    price: Decimal


@dataclass(frozen=True, eq=False)
class Route:
    """A driving route: [lon, lat] points and the distance along the route to each of them.

    Geometry miles are the single source of distance for positions, legs and totals.
    """

    points: geo.FloatArray
    cumulative_miles: geo.FloatArray

    @classmethod
    def from_points(cls, points: Sequence[Sequence[float]] | geo.FloatArray) -> Self:
        kept, miles = geo.advancing_points(_validated_points(points))
        if len(kept) < _MIN_ROUTE_POINTS:
            raise SameLocationError
        kept.setflags(write=False)
        miles.setflags(write=False)
        return cls(kept, miles)

    @property
    def length_miles(self) -> float:
        return float(self.cumulative_miles[-1])

    @property
    def length_hundredths(self) -> int:
        return to_hundredths(self.length_miles)

    def resampled(self, step_miles: float) -> tuple[geo.FloatArray, geo.FloatArray]:
        return geo.resample(self.points, self.cumulative_miles, step_miles)

    def simplified(self, tolerance_degrees: float) -> geo.FloatArray:
        return geo.simplify(self.points, tolerance_degrees)


def _validated_points(points: Sequence[Sequence[float]] | geo.FloatArray) -> geo.FloatArray:
    try:
        raw = np.asarray(points)
    except (TypeError, ValueError) as error:
        raise DegenerateRouteError from error
    # Only integer or float arrays: an array of numeric strings would otherwise be converted.
    if raw.dtype.kind not in "iuf":
        raise DegenerateRouteError
    array = raw.astype(np.float64)
    if array.shape[1:] != (2,) or len(array) < _MIN_ROUTE_POINTS:
        raise DegenerateRouteError
    lon, lat = array[:, 0], array[:, 1]
    # Written so NaN fails the check as well.
    if not ((np.abs(lon) <= geo.MAX_LONGITUDE).all() and (np.abs(lat) <= geo.MAX_LATITUDE).all()):
        raise DegenerateRouteError
    return array


@dataclass(frozen=True, slots=True)
class Candidate:
    """A station reachable from the route, placed at a route position."""

    station: Station
    position: int  # hundredths of a mile from the origin
    offset_miles: float

    @property
    def route_mile(self) -> float:
        return self.position / HUNDREDTHS_PER_MILE


@dataclass(frozen=True, slots=True)
class FuelStop:
    sequence: int
    candidate: Candidate
    gallons: Decimal
    cost: Decimal

    @property
    def station(self) -> Station:
        return self.candidate.station

    @property
    def price(self) -> Decimal:
        return self.candidate.station.price


@dataclass(frozen=True, slots=True)
class FuelPlan:
    stops: tuple[FuelStop, ...]
    total_cost: Decimal
    total_gallons_purchased: Decimal
    total_gallons_consumed: Decimal
    starting_fuel_gallons: Decimal
