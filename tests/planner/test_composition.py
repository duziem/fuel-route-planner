import json
from collections.abc import Iterator

import pytest
import responses
from django.core.cache import caches
from django.test import override_settings
from responses import matchers

from planner import composition
from planner.application.deadline import Deadline
from planner.application.errors import UpstreamUnavailableError
from planner.application.plan_route import PlanSettings
from planner.application.ports import PlanKey, RoutingProfile
from planner.domain.errors import RouteNotFoundError
from planner.domain.models import Coordinate, Place
from tests.planner.domain.factories import load_route_points
from tests.planner.infrastructure.routing.conftest import fixture_bytes

NYC = Coordinate(40.7128, -74.006)
LA = Coordinate(34.0522, -118.2437)


@pytest.fixture(autouse=True)
def empty_counters() -> Iterator[None]:
    caches["counters"].clear()
    caches["default"].clear()
    yield
    caches["counters"].clear()
    caches["default"].clear()


@override_settings(
    ROUTING_PROVIDER="ors",
    ORS_API_KEY="key-1",
    ORS_BASE_URL="https://ors.test/ors",
    ROUTING_SNAP_RADIUS_METRES=3000,
)
@responses.activate
def test_openrouteservice_is_wired_with_its_settings() -> None:
    responses.post(
        "https://ors.test/ors/v2/directions/driving-hgv/geojson",
        body=fixture_bytes("ors/route_nyc_la_hgv.json"),
        match=[matchers.header_matcher({"Authorization": "key-1"})],
    )
    provider = composition.routing_provider()
    assert provider.profile == RoutingProfile("openrouteservice", "driving-hgv", ("ferries",), 3000)
    result = provider.route(NYC, LA, Deadline(5))
    assert result.route.length_miles > 2700
    sent = json.loads(responses.calls[0].request.body or b"")
    assert sent["radiuses"] == [3000, 3000]
    assert "fuel-route-planner" in responses.calls[0].request.headers["User-Agent"]


@override_settings(ROUTING_PROVIDER="osrm", OSRM_BASE_URL="https://osrm.test")
@responses.activate
def test_osrm_is_selected_by_setting() -> None:
    route = {
        "geometry": {
            "type": "LineString",
            "coordinates": load_route_points("route_nyc_la_hgv.json"),
        },
        "distance": 1.0,
        "duration": 1.0,
    }
    responses.get(
        "https://osrm.test/route/v1/driving/-74.006000,40.712800;-118.243700,34.052200",
        json={"code": "Ok", "routes": [route]},
    )
    provider = composition.routing_provider()
    assert provider.profile.provider == "osrm"
    assert provider.route(NYC, LA, Deadline(5)).route.length_miles > 2700
    assert "Authorization" not in responses.calls[0].request.headers


@responses.activate
def test_each_provider_can_be_built_by_name() -> None:
    responses.post(
        "https://api.heigit.org/openrouteservice/v2/directions/driving-hgv/geojson",
        status=404,
        body=fixture_bytes("ors/error_2009_route_not_found.json"),
    )
    assert composition.build_routing_provider("osrm").profile.provider == "osrm"
    with pytest.raises(RouteNotFoundError):
        composition.build_routing_provider("ors").route(NYC, LA, Deadline(5))


@override_settings(ORS_API_KEY="", ROUTING_PROVIDER="osrm")
def test_no_geocoder_without_a_key() -> None:
    assert composition.geocoder() is None


@override_settings(
    ORS_API_KEY="key-2", ROUTING_PROVIDER="osrm", ORS_GEOCODE_BASE_URL="https://p.test/v1"
)
@responses.activate
def test_geocoder_uses_the_ors_key_whichever_router_is_chosen() -> None:
    responses.get(
        "https://p.test/v1/search",
        body=fixture_bytes("pelias/search_address.json"),
        match=[matchers.header_matcher({"Authorization": "key-2"})],
    )
    geocoder = composition.geocoder()
    assert geocoder is not None
    assert geocoder.geocode("233 S Wacker Dr, Chicago, IL", "IL", Deadline(5)).state == "IL"


@override_settings(DIRECTIONS_BUDGET_PER_MINUTE=2, GEOCODE_BUDGET_PER_MINUTE=1)
def test_budgets_use_their_limits_and_the_counters_store() -> None:
    directions, geocoding = composition.directions_budget(), composition.geocode_budget()
    directions.acquire()
    directions.acquire()
    with pytest.raises(UpstreamUnavailableError):
        directions.acquire()
    geocoding.acquire()
    with pytest.raises(UpstreamUnavailableError):
        geocoding.acquire()
    assert any(key.startswith(":1:budget:") for key in caches["counters"]._cache)  # type: ignore[attr-defined]
    caches["default"].clear()
    with pytest.raises(UpstreamUnavailableError):
        directions.acquire()


def test_plan_and_geocode_caches_use_the_default_store() -> None:
    key = PlanKey(RoutingProfile("osrm", "driving", (), 5000), NYC, LA, "a", "b")
    composition.plan_cache().store_failure(key, RouteNotFoundError())
    with pytest.raises(RouteNotFoundError):
        composition.plan_cache().get(key)
    assert len(caches["default"]._cache) == 1  # type: ignore[attr-defined]
    assert composition.geocode_cache().get("Chicago", None) is None


@override_settings(GEOCODE_MIN_CONFIDENCE=0.6)
def test_geocode_cache_entries_depend_on_the_confidence_threshold() -> None:
    composition.geocode_cache().store("Chicago", None, Place("Chicago", "IL", NYC))
    composition.geocode_cache.cache_clear()
    with override_settings(GEOCODE_MIN_CONFIDENCE=0.9):
        assert composition.geocode_cache().get("Chicago", None) is None


def test_the_usa_outline_is_loaded_once_from_the_data_directory() -> None:
    usa = composition.usa_boundary()
    assert usa is composition.usa_boundary()
    assert usa.contains(Coordinate(41.8781, -87.6298))
    assert not usa.contains(Coordinate(43.6532, -79.3832))


@override_settings(CORRIDOR_MILES=2.5)
def test_the_use_case_is_wired_with_the_process_wide_adapters() -> None:
    use_case = composition.plan_route()
    assert use_case is composition.plan_route()
    assert use_case.settings == PlanSettings(corridor_miles=2.5)
    assert use_case.provider is composition.routing_provider()
    assert use_case.stations is composition.station_index_source()
    assert use_case.plan_cache is composition.plan_cache()
    assert use_case.directions_budget is composition.directions_budget()
    assert use_case.resolver is composition.location_resolver()
