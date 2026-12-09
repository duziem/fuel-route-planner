import math
from collections.abc import Sequence

import numpy as np
import pytest

from planner.domain.corridor import StationIndex
from planner.domain.geo import MILES_PER_DEGREE
from planner.domain.models import Candidate, Route, Station, to_hundredths

from .factories import load_route, make_station, synthetic_us_stations

# A straight 69-mile route due north along the 100th meridian.
MERIDIAN = Route.from_points([[-100.0, 40.0], [-100.0, 41.0]])


def east_of(route_lat: float, miles: float) -> float:
    """Longitude `miles` east of the 100th meridian at `route_lat`, in the matcher's metric."""
    return -100.0 + miles / (MILES_PER_DEGREE * math.cos(math.radians(route_lat)))


def sample_lat(index: int) -> float:
    return 40.0 + index * 0.5 / MILES_PER_DEGREE


def matched(candidates: Sequence[Candidate]) -> dict[int, tuple[int, float]]:
    return {c.station.id: (c.position, c.offset_miles) for c in candidates}


def test_station_on_the_route_matches_its_route_mile() -> None:
    station = make_station(1, lat=sample_lat(40), lng=-100.0)
    [candidate] = StationIndex([station]).match(MERIDIAN, corridor_miles=5)
    assert candidate.station is station
    assert candidate.position == 2_000
    assert candidate.route_mile == 20.0
    assert candidate.offset_miles == pytest.approx(0.0, abs=1e-9)


def test_station_just_inside_the_corridor_matches() -> None:
    lat = sample_lat(40)
    [candidate] = StationIndex([make_station(1, lat=lat, lng=east_of(lat, 4.99))]).match(
        MERIDIAN, corridor_miles=5
    )
    assert candidate.offset_miles == pytest.approx(4.99)


def test_station_just_outside_the_corridor_is_dropped() -> None:
    lat = sample_lat(40)
    index = StationIndex([make_station(1, lat=lat, lng=east_of(lat, 5.01))])
    assert index.match(MERIDIAN, corridor_miles=5) == []


def test_stations_behind_the_origin_and_past_the_destination_map_to_the_ends() -> None:
    before = make_station(1, lat=39.96, lng=-100.0)
    after = make_station(2, lat=41.04, lng=-100.0)
    result = matched(StationIndex([before, after]).match(MERIDIAN, corridor_miles=5))
    assert result[1][0] == 0
    assert result[2][0] == MERIDIAN.length_hundredths
    assert result[1][1] == pytest.approx(0.04 * MILES_PER_DEGREE)


def test_out_and_back_route_uses_the_first_pass() -> None:
    # North along -100, across to -99.9, then back south. The station is nearer the return leg.
    route = Route.from_points([[-100.0, 40.0], [-100.0, 41.0], [-99.9, 41.0], [-99.9, 40.0]])
    station = make_station(1, lat=40.5, lng=-99.91)
    [candidate] = StationIndex([station]).match(route, corridor_miles=5)
    assert candidate.route_mile == pytest.approx(0.5 * MILES_PER_DEGREE, abs=0.26)
    assert candidate.offset_miles == pytest.approx(
        0.09 * MILES_PER_DEGREE * math.cos(math.radians(40.5)), abs=0.01
    )


def test_stations_sharing_a_route_mile_reduce_to_the_cheapest_lowest_id() -> None:
    lat = sample_lat(10)
    stations = [
        make_station(9, "3.500", lat=lat, lng=-100.0),
        make_station(5, "3.200", lat=lat, lng=-100.01),
        make_station(4, "3.200", lat=lat, lng=-99.99),
        make_station(6, "3.100", lat=sample_lat(20), lng=-100.0),
    ]
    candidates = StationIndex(stations).match(MERIDIAN, corridor_miles=5)
    assert [(c.station.id, c.position) for c in candidates] == [(4, 500), (6, 1_000)]


def test_candidates_are_sorted_by_position() -> None:
    stations = [make_station(i, lat=sample_lat(100 - i), lng=-100.0) for i in range(1, 20)]
    positions = [c.position for c in StationIndex(stations).match(MERIDIAN, corridor_miles=1)]
    assert positions == sorted(positions)
    assert len(set(positions)) == len(positions) == 19


def test_empty_index_matches_nothing() -> None:
    index = StationIndex([])
    assert len(index) == 0
    assert index.match(MERIDIAN, corridor_miles=5) == []


def test_index_reports_its_size() -> None:
    assert len(StationIndex([make_station(1), make_station(2)])) == 2


@pytest.mark.parametrize("corridor", [0.49, 10.01, 0.0, -1.0, math.nan])
def test_corridor_outside_the_supported_range_is_rejected(corridor: float) -> None:
    with pytest.raises(ValueError, match="corridor_miles"):
        StationIndex([]).match(MERIDIAN, corridor_miles=corridor)


@pytest.mark.parametrize("step", [0.0, -0.5, math.nan])
def test_resample_step_must_be_positive(step: float) -> None:
    with pytest.raises(ValueError, match="step_miles"):
        StationIndex([]).match(MERIDIAN, corridor_miles=5, step_miles=step)


@pytest.mark.parametrize(("offset", "found"), [(9.9, True), (10.1, False)])
def test_padding_reaches_a_wide_corridor_at_alaskan_latitudes(offset: float, found: bool) -> None:
    # At 64-65 degrees north a 0.1-degree cell is only ~3 miles wide, so a 10-mile corridor
    # spans four cells to each side.
    route = Route.from_points([[-147.0, 63.0], [-147.0, 65.0]])
    lat = 64.0
    lng = -147.0 + offset / (MILES_PER_DEGREE * math.cos(math.radians(lat)))
    candidates = StationIndex([make_station(1, lat=lat, lng=lng)]).match(route, corridor_miles=10)
    assert bool(candidates) is found


@pytest.mark.parametrize("corridor", [0.5, 5.0, 10.0])
@pytest.mark.parametrize("fixture", ["route_nyc_la_hgv.json", "route_seattle_anchorage_hgv.json"])
def test_grid_matching_equals_brute_force_on_recorded_routes(fixture: str, corridor: float) -> None:
    route = load_route(fixture)
    stations = synthetic_us_stations(route, count=2_000, seed=11)
    # Move a share of the stations to random spots near the route so every corridor width,
    # including at Alaskan latitudes, has many stations close to its edge.
    rng = np.random.default_rng(5)
    near = route.points[rng.integers(0, len(route.points), 600)]
    jitter = rng.uniform(-0.3, 0.3, size=near.shape)
    stations[:600] = [
        make_station(s.id, str(s.price), lat=float(lat), lng=float(lon))
        for s, (lon, lat) in zip(stations[:600], near + jitter, strict=True)
    ]

    candidates = StationIndex(stations).match(route, corridor_miles=corridor)

    expected = brute_force(stations, route, corridor)
    assert len(candidates) > 10
    assert [c.station.id for c in candidates] == [c.station.id for c in expected]
    assert [c.position for c in candidates] == [c.position for c in expected]
    assert [c.offset_miles for c in candidates] == pytest.approx([c.offset_miles for c in expected])


def brute_force(stations: Sequence[Station], route: Route, corridor: float) -> list[Candidate]:
    """Every station against every sample, then the documented assignment and reduction rules."""
    miles, samples = route.resampled(0.5)
    scale = np.cos(np.radians(samples[:, 1])) * MILES_PER_DEGREE
    best: dict[int, Candidate] = {}
    for station in stations:
        dx = (station.location.lng - samples[:, 0]) * scale
        dy = (station.location.lat - samples[:, 1]) * MILES_PER_DEGREE
        distances = np.hypot(dx, dy)
        inside = np.flatnonzero(distances <= corridor)
        if len(inside) == 0:
            continue
        breaks = np.flatnonzero(np.diff(inside) > 1)
        first_run = inside[: breaks[0] + 1] if len(breaks) else inside
        nearest = int(first_run[np.argmin(distances[first_run])])
        candidate = Candidate(station, to_hundredths(miles[nearest]), float(distances[nearest]))
        current = best.get(candidate.position)
        key = (station.price, station.id)
        if current is None or key < (current.station.price, current.station.id):
            best[candidate.position] = candidate
    return sorted(best.values(), key=lambda c: c.position)
