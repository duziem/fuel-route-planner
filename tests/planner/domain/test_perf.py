import statistics
import time

import pytest

from planner.domain.corridor import StationIndex
from planner.domain.models import Route
from planner.domain.money import build_fuel_plan
from planner.domain.optimizer import plan_purchases

from .factories import load_route, load_route_points, synthetic_us_stations

pytestmark = pytest.mark.perf

RUNS = 7
BUDGET_MS = 150.0


def test_uncached_local_compute_for_new_york_to_los_angeles_is_fast() -> None:
    points = load_route_points("route_nyc_la_hgv.json")
    index = StationIndex(synthetic_us_stations(load_route("route_nyc_la_hgv.json")))

    def compute() -> None:
        route = Route.from_points(points)
        candidates = index.match(route, corridor_miles=5)
        build_fuel_plan(
            plan_purchases(candidates, route.length_hundredths), route.length_hundredths
        )
        route.simplified(tolerance_degrees=0.0005)

    timings = []
    for _ in range(RUNS):
        started = time.perf_counter()
        compute()
        timings.append((time.perf_counter() - started) * 1000)

    assert statistics.median(timings) <= BUDGET_MS, timings
