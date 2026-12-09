"""Whole requests through the real composition, station data and USA outline, with routes
answered from recorded provider geometries (no network)."""

import itertools
import json
import logging
from collections.abc import Iterator
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import pytest
import responses
from django.conf import settings
from django.core.cache import caches
from django.test import Client, override_settings
from pytest_django import DjangoDbBlocker

from planner import composition
from planner.application.deadline import Deadline
from planner.application.plan_route import PlanTrace
from planner.application.ports import RouteResult, RoutingProfile
from planner.domain.errors import RouteNotFoundError
from planner.domain.models import Coordinate, Route
from planner.domain.regions import US_STATE_CODES
from planner.infrastructure.data_loading.loader import ReferenceFiles, load_reference_data
from planner.infrastructure.models import Place, Station
from tests.planner.infrastructure.routing.conftest import fixture_bytes

from .conftest import URL

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
# Recorded ends lie within this distance of the gazetteer point a city name resolves to.
_SAME_END_MILES = 10
_RANGE_MILES = 500
_MPG = 10


def _recorded() -> list[tuple[list[list[float]], float, float]]:
    routes = []
    for name in ("route_nyc_la_hgv.json", "route_seattle_anchorage_hgv.json"):
        feature = json.loads((FIXTURES / "ors" / name).read_text())["features"][0]
        summary = feature["properties"]["summary"]
        routes.append(
            (feature["geometry"]["coordinates"], summary["distance"], summary["duration"])
        )
    for path in sorted((FIXTURES / "routes").glob("*.json")):
        body = json.loads(path.read_text())
        routes.append((body["coordinates"], body["distance_metres"], body["duration_seconds"]))
    return routes


class RecordedRoutes:
    """A routing provider that answers from recorded geometries whose ends match the request,
    and finds no route otherwise."""

    profile = RoutingProfile("recorded", "driving", (), 5000)

    def __init__(self) -> None:
        self._routes = _recorded()
        self.calls: list[tuple[Coordinate, Coordinate]] = []

    def route(self, start: Coordinate, finish: Coordinate, deadline: Deadline) -> RouteResult:
        self.calls.append((start, finish))
        for points, distance, duration in self._routes:
            first = Coordinate(points[0][1], points[0][0])
            last = Coordinate(points[-1][1], points[-1][0])
            if (
                first.distance_miles(start) < _SAME_END_MILES
                and last.distance_miles(finish) < _SAME_END_MILES
            ):
                return RouteResult(Route.from_points(points), distance, duration)
        raise RouteNotFoundError


@pytest.fixture(scope="module")
def reference_data(django_db_setup: None, django_db_blocker: DjangoDbBlocker) -> Iterator[None]:
    with django_db_blocker.unblock():
        load_reference_data(ReferenceFiles.in_directory(settings.DATA_DIR), strict=True)
        yield
        Station.objects.all().delete()
        Place.objects.all().delete()


@pytest.fixture
def recorded(
    reference_data: None, db: None, monkeypatch: pytest.MonkeyPatch
) -> Iterator[RecordedRoutes]:
    provider = RecordedRoutes()
    monkeypatch.setattr(composition, "routing_provider", lambda: provider)
    monkeypatch.setattr(composition, "geocoder", lambda: None)
    for alias in ("default", "counters"):
        caches[alias].clear()
    yield provider
    for alias in ("default", "counters"):
        caches[alias].clear()


def plan(client: Client, start: str, finish: str) -> dict[str, Any]:
    response = client.get(URL, {"start": start, "finish": finish})
    assert response.status_code == 200, response.json()
    body: dict[str, Any] = response.json()
    return body


def assert_reconciles(body: dict[str, Any]) -> None:
    """The money and the tank add up, and the truck never runs past its range."""
    stops = body["fuel_stops"]
    summary = body["summary"]
    for stop in stops:
        price, gallons = Decimal(stop["price_per_gallon"]), Decimal(stop["gallons"])
        cost = (price * gallons).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        assert Decimal(stop["cost"]) == cost
    assert Decimal(summary["total_fuel_cost"]) == sum(Decimal(s["cost"]) for s in stops)
    purchased = sum((Decimal(s["gallons"]) for s in stops), Decimal(0))
    assert Decimal(summary["total_gallons_purchased"]) == purchased
    consumed = Decimal(summary["total_gallons_consumed"])
    assert purchased == max(Decimal(0), consumed - Decimal(summary["starting_fuel_gallons"]))
    assert summary["stops"] == len(stops)
    length = float(consumed) * _MPG
    fuel, here = float(_RANGE_MILES), 0.0
    for sequence, stop in enumerate(stops, 1):
        assert stop["sequence"] == sequence
        assert stop["route_mile"] > here
        fuel -= stop["route_mile"] - here
        assert fuel >= -1e-9, f"ran dry before stop {sequence}"
        fuel += float(stop["gallons"]) * _MPG
        assert fuel <= _RANGE_MILES + 1e-9, f"overfilled at stop {sequence}"
        here = stop["route_mile"]
    assert fuel - (length - here) >= -1e-9, "ran dry before the finish"
    assert abs(length - body["route"]["distance_miles"]) < 0.1


# With the $20 planning cost of a stop, the recorded routes stop as few times as their stations
# allow (4 and 5) or close to it; minimising fuel alone would stop 10, 11 and 18 times to save a
# few dollars.
@pytest.mark.parametrize(
    ("start", "finish", "stops"),
    [
        ("Chicago, IL", "Los Angeles, CA", 4),
        ("New York, NY", "Los Angeles, CA", 5),
        ("Miami, FL", "Seattle, WA", 7),
    ],
)
def test_cross_country_plans_reconcile(
    client: Client, recorded: RecordedRoutes, start: str, finish: str, stops: int
) -> None:
    body = plan(client, start, finish)
    assert len(body["fuel_stops"]) == stops
    assert all(Decimal(stop["gallons"]) >= 1 for stop in body["fuel_stops"])
    assert body["summary"]["assumptions"]["stop_cost_for_planning"] == "20.00"
    assert_reconciles(body)
    assert body["meta"]["external_calls"] == 1
    assert {stop["state"] for stop in body["fuel_stops"]} <= US_STATE_CODES


def test_a_hand_checked_cross_country_plan(client: Client, recorded: RecordedRoutes) -> None:
    body = plan(client, "Chicago, IL", "Los Angeles, CA")
    stops = body["fuel_stops"]
    # Consumption: every mile of the route at 10 mpg, of which 50 gallons were in the tank.
    assert body["summary"]["total_gallons_consumed"] == "201.562"
    assert body["summary"]["total_gallons_purchased"] == "151.562"
    # Each stop's cost is its gallons times its price, rounded to the cent, and they add up.
    lines = [
        (Decimal(s["gallons"]) * Decimal(s["price_per_gallon"])).quantize(Decimal("0.01"))
        for s in stops
    ]
    assert [Decimal(s["cost"]) for s in stops] == lines
    assert Decimal(body["summary"]["total_fuel_cost"]) == sum(lines)
    # Each leg between stops (and from the start, and to the finish) is within the range.
    miles = [0.0, *(s["route_mile"] for s in stops), body["route"]["distance_miles"]]
    assert all(b - a <= _RANGE_MILES for a, b in itertools.pairwise(miles))


def test_a_trip_within_one_tank_needs_no_fuel(client: Client, recorded: RecordedRoutes) -> None:
    body = plan(client, "Dallas, TX", "Fort Worth, TX")
    assert body["fuel_stops"] == []
    assert body["summary"]["total_fuel_cost"] == "0.00"
    assert 30 < body["route"]["distance_miles"] < 35
    assert_reconciles(body)


def test_a_route_through_ontario_buys_fuel_in_the_us(
    client: Client, recorded: RecordedRoutes
) -> None:
    body = plan(client, "Chicago, IL", "Buffalo, NY")
    line = body["map"]["geojson"]["features"][0]["geometry"]["coordinates"]
    usa = composition.usa_boundary()
    assert any(not usa.contains(Coordinate(lat, lng)) for lng, lat in line)
    assert body["route"]["distance_miles"] > _RANGE_MILES
    assert len(body["fuel_stops"]) == 1
    assert body["fuel_stops"][0]["state"] in {"IL", "IN", "MI"}
    assert_reconciles(body)


def test_alaska_is_out_of_reach_without_stations_on_the_way(
    client: Client, recorded: RecordedRoutes
) -> None:
    response = client.get(URL, {"start": "Seattle, WA", "finish": "Anchorage, AK"})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "no_feasible_fuel_plan"
    assert 0 < error["details"]["gap_start_mile"] < error["details"]["gap_end_mile"]


def test_islands_have_no_drivable_route(client: Client, recorded: RecordedRoutes) -> None:
    response = client.get(URL, {"start": "Honolulu, HI", "finish": "Los Angeles, CA"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "route_not_found"


def test_a_repeated_plan_is_identical_and_free(client: Client, recorded: RecordedRoutes) -> None:
    first = plan(client, "Chicago, IL", "Los Angeles, CA")
    second = plan(client, "Chicago, IL", "Los Angeles, CA")
    assert second["meta"]["cache"] == "hit"
    assert second["meta"]["external_calls"] == 0
    assert len(recorded.calls) == 1
    for body in (first, second):
        del body["meta"]
        del body["map"]["url"]
    assert first == second


def test_a_failure_from_the_plan_cache_is_identical(
    client: Client, recorded: RecordedRoutes
) -> None:
    query = {"start": "Seattle, WA", "finish": "Anchorage, AK"}
    first, second = client.get(URL, query), client.get(URL, query)
    assert first.json() == second.json()
    assert len(recorded.calls) == 1


@pytest.mark.parametrize(
    ("query", "label"),
    [
        ("Washington, D.C.", "Washington, DC"),
        ("Chicago, IL, USA", "Chicago, IL"),
        ("Chicago, IL 60601", "Chicago, IL"),
        ("Chicago, IL 60601-1234", "Chicago, IL"),
        ("Cañon City, CO", "Cañon City, CO"),
        ("Saint Louis, Missouri", "St. Louis, MO"),
        ("Mexico, MO", "Mexico, MO"),
        ("Ontario, CA", "Ontario, CA"),
        ("Canada, KY", "Canada, KY"),
    ],
)
def test_everyday_forms_resolve_offline(recorded: RecordedRoutes, query: str, label: str) -> None:
    trace = PlanTrace()
    resolved = composition.location_resolver().resolve(query, "start", Deadline(5), trace)
    assert resolved.label == label
    assert resolved.resolved_by == "gazetteer"
    assert trace.logical_calls == 0


@pytest.mark.parametrize(
    ("start", "code"),
    [
        ("San Juan, PR", "location_outside_usa"),
        ("Toronto, ON", "location_outside_usa"),
        ("Tijuana, BCN", "location_outside_usa"),
        ("32.5149,-117.0382", "location_outside_usa"),  # Tijuana
        ("25.0,-90.0", "location_outside_usa"),  # Gulf of Mexico
        # Navy Pier, Chicago: over Lake Michigan, outside the shoreline outline.
        ("41.8917,-87.6086", "location_outside_usa"),
        ("-87.6298,41.8781", "invalid_request"),
        ("Springfield", "unsupported_location_format"),
        ("Nowhereville, IL", "location_not_found"),
    ],
)
def test_locations_the_service_cannot_use(
    client: Client, recorded: RecordedRoutes, start: str, code: str
) -> None:
    response = client.get(URL, {"start": start, "finish": "Los Angeles, CA"})
    assert response.json()["error"]["code"] == code
    assert recorded.calls == []


def test_the_shore_next_to_a_pier_is_inside(recorded: RecordedRoutes) -> None:
    resolved = composition.location_resolver().resolve(
        "41.8916,-87.6200", "start", Deadline(5), PlanTrace()
    )
    assert resolved.resolved_by == "coordinates"


@override_settings(
    ROUTING_PROVIDER="ors",
    ORS_API_KEY="e2e-key-0123456789",
    ORS_BASE_URL="https://ors.test/ors",
)
@responses.activate
def test_a_plan_through_the_openrouteservice_adapter(
    client: Client, reference_data: None, db: None, caplog: pytest.LogCaptureFixture
) -> None:
    caches["default"].clear()
    responses.post(
        "https://ors.test/ors/v2/directions/driving-hgv/geojson",
        body=fixture_bytes("ors/route_nyc_la_hgv.json"),
    )
    caplog.set_level(logging.INFO, logger="planner.api")
    body = plan(client, "40.7128,-74.006", "34.0522,-118.2437")
    assert body["meta"]["routing_provider"] == "openrouteservice"
    assert body["meta"]["routing_profile"] == "driving-hgv"
    assert body["meta"]["avoid"] == ["ferries"]
    assert_reconciles(body)
    sent = json.loads(responses.calls[0].request.body or b"")
    assert sent["coordinates"] == [[-74.006, 40.7128], [-118.2437, 34.0522]]
    (line,) = [r.getMessage() for r in caplog.records if r.name == "planner.api.views"]
    assert "http_attempts=1" in line
    assert "logical_calls=1" in line
    caches["default"].clear()
