import math
from decimal import Decimal

import numpy as np
import pytest

from planner.domain.errors import DegenerateRouteError, SameLocationError
from planner.domain.geo import MILES_PER_DEGREE
from planner.domain.models import Candidate, Coordinate, Route, to_hundredths

from .factories import load_route, make_station


def test_route_from_points_measures_geometry_miles() -> None:
    route = Route.from_points([[-100.0, 40.0], [-100.0, 41.0], [-100.0, 42.0]])
    assert route.length_miles == pytest.approx(2 * MILES_PER_DEGREE)
    assert route.length_hundredths == round(2 * MILES_PER_DEGREE * 100)
    assert route.cumulative_miles.tolist() == pytest.approx(
        [0.0, MILES_PER_DEGREE, 2 * MILES_PER_DEGREE]
    )


def test_route_drops_consecutive_duplicate_points() -> None:
    route = Route.from_points([[-100.0, 40.0], [-100.0, 40.0], [-100.0, 41.0], [-100.0, 41.0]])
    assert route.points.tolist() == [[-100.0, 40.0], [-100.0, 41.0]]


def test_route_arrays_are_read_only() -> None:
    route = Route.from_points([[-100.0, 40.0], [-100.0, 41.0]])
    with pytest.raises(ValueError, match="read-only"):
        route.points[0, 0] = 0.0
    with pytest.raises(ValueError, match="read-only"):
        route.cumulative_miles[0] = 1.0


def test_route_with_all_points_identical_is_same_location() -> None:
    with pytest.raises(SameLocationError):
        Route.from_points([[-100.0, 40.0], [-100.0, 40.0], [-100.0, 40.0]])


@pytest.mark.parametrize(
    "points",
    [
        [],
        [[-100.0, 40.0]],
        [[-100.0, 40.0], [-100.0]],
        [[-100.0, 40.0, 10.0], [-100.0, 41.0, 12.0]],
        [-100.0, 40.0],
        [[-100.0, 40.0], [math.nan, 41.0]],
        [[-100.0, 40.0], [math.inf, 41.0]],
        [[-100.0, 40.0], [-100.0, 90.5]],
        [[-100.0, 40.0], [-180.5, 41.0]],
        [[-100.0, 40.0], ["west", 41.0]],
        [[-100.0, 40.0], [None, 41.0]],
    ],
)
def test_broken_geometry_is_a_degenerate_route(points: object) -> None:
    with pytest.raises(DegenerateRouteError):
        Route.from_points(points)  # type: ignore[arg-type]


def test_route_accepts_a_numpy_array() -> None:
    route = Route.from_points(np.array([[-100.0, 40.0], [-99.0, 40.0]]))
    assert route.length_miles > 0


def test_route_resampled_spans_the_whole_route() -> None:
    route = Route.from_points([[-100.0, 40.0], [-100.0, 41.0]])
    miles, samples = route.resampled(step_miles=0.5)
    assert miles[-1] == route.length_miles
    assert samples[-1].tolist() == pytest.approx([-100.0, 41.0])


def test_route_simplified_keeps_endpoints() -> None:
    route = load_route("route_nyc_la_hgv.json")
    simplified = route.simplified(tolerance_degrees=0.0005)
    assert simplified[0].tolist() == route.points[0].tolist()
    assert simplified[-1].tolist() == route.points[-1].tolist()
    assert len(simplified) < len(route.points)


def test_recorded_new_york_to_los_angeles_route_length() -> None:
    route = load_route("route_nyc_la_hgv.json")
    # The provider reports 4,466,837.8 m (2,775.6 mi); geometry miles agree within 0.5%.
    assert route.length_miles == pytest.approx(2775.6, rel=0.005)


def test_to_hundredths_rounds_to_the_nearest_hundredth() -> None:
    assert to_hundredths(500.0) == 50_000
    assert to_hundredths(500.004) == 50_000
    assert to_hundredths(500.006) == 50_001


def test_coordinate_distance_in_miles() -> None:
    a = Coordinate(lat=40.0, lng=-100.0)
    assert a.distance_miles(Coordinate(lat=41.0, lng=-100.0)) == pytest.approx(MILES_PER_DEGREE)


@pytest.mark.parametrize(
    ("lat", "lng"), [(90.1, 0.0), (-90.1, 0.0), (0.0, 180.1), (0.0, -180.1), (math.nan, 0.0)]
)
def test_coordinate_rejects_out_of_range_values(lat: float, lng: float) -> None:
    with pytest.raises(ValueError, match="must be between"):
        Coordinate(lat=lat, lng=lng)


def test_candidate_route_mile_comes_from_the_integer_position() -> None:
    candidate = Candidate(station=make_station(1), position=12_345, offset_miles=1.5)
    assert candidate.route_mile == 123.45


def test_station_price_is_a_decimal() -> None:
    assert make_station(1, "3.12345678").price == Decimal("3.12345678")


@pytest.mark.parametrize(
    "points",
    [[["1.5", "2"], ["3", "4"]], [[True, False], [True, True]], [[1, 2], [None, 4]]],
)
def test_route_points_must_be_numbers(points: list[list[object]]) -> None:
    with pytest.raises(DegenerateRouteError):
        Route.from_points(points)  # type: ignore[arg-type]
