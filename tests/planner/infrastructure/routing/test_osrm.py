import json

import pytest

from planner.application.deadline import Deadline
from planner.application.errors import (
    UpstreamError,
    UpstreamTimeoutError,
    UpstreamUnavailableError,
)
from planner.application.ports import RoutingProfile
from planner.domain.errors import LocationNotRoutableError, RouteNotFoundError, SameLocationError
from planner.domain.models import Coordinate
from planner.infrastructure.routing.osrm import OsrmRoutingProvider
from tests.planner.domain.factories import load_route_points
from tests.planner.infrastructure.fakes import FakeTransport, hang, json_response
from tests.planner.infrastructure.routing.conftest import fixture_bytes, instant_client

NYC = Coordinate(40.7128, -74.006)
LA = Coordinate(34.0522, -118.2437)
BASE = "https://osrm.test"


def provider(transport: FakeTransport, radius: int = 5000) -> OsrmRoutingProvider:
    return OsrmRoutingProvider(instant_client("osrm")(transport), BASE, radius)


def osrm_body(
    coordinates: object, distance: object = 4_496_000.0, duration: object = 179_000.0
) -> str:
    route = {
        "geometry": {"type": "LineString", "coordinates": coordinates},
        "distance": distance,
        "duration": duration,
    }
    return json.dumps({"code": "Ok", "routes": [route], "waypoints": []})


def test_profile_is_car_with_nothing_avoided() -> None:
    assert provider(FakeTransport(), radius=2500).profile == RoutingProfile(
        "osrm", "driving", (), 2500
    )


def test_cross_country_route() -> None:
    points = load_route_points("route_nyc_la_hgv.json")
    result = provider(FakeTransport(json_response(osrm_body(points)))).route(NYC, LA, Deadline(5))
    assert result.route.length_miles == pytest.approx(2775.6, abs=0.5)
    assert result.provider_distance_metres == 4_496_000.0
    assert result.duration_seconds == 179_000.0


def test_request_asks_for_the_full_geojson_geometry_and_snapping_radius() -> None:
    transport = FakeTransport(json_response(osrm_body([[1, 2], [3, 4]])))
    provider(transport, radius=4000).route(NYC, LA, Deadline(5))
    [request] = transport.requests
    assert request.method == "GET"
    assert request.url == f"{BASE}/route/v1/driving/-74.006000,40.712800;-118.243700,34.052200"
    assert request.params == {
        "overview": "full",
        "geometries": "geojson",
        "radiuses": "4000;4000",
        "steps": "false",
        "alternatives": "false",
    }
    assert "exclude" not in (request.params or {})
    assert "Authorization" not in request.headers


def test_no_road_near_the_start_from_the_recorded_response() -> None:
    body = fixture_bytes("osrm/error_no_segment.json")
    with pytest.raises(LocationNotRoutableError) as raised:
        provider(FakeTransport(json_response(body, status=400))).route(NYC, LA, Deadline(5))
    assert raised.value.end == "start"


def test_no_road_near_the_finish() -> None:
    body = '{"code": "NoSegment", "message": "Could not find a matching segment for coordinate 1"}'
    with pytest.raises(LocationNotRoutableError) as raised:
        provider(FakeTransport(json_response(body, status=400))).route(NYC, LA, Deadline(5))
    assert raised.value.end == "finish"


def test_no_route_from_the_recorded_response() -> None:
    body = fixture_bytes("osrm/error_no_route.json")
    with pytest.raises(RouteNotFoundError):
        provider(FakeTransport(json_response(body, status=400))).route(NYC, LA, Deadline(5))


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (400, '{"code": "InvalidValue", "message": "Exclude flag combination is not supported."}'),
        (400, '{"code": "TooBig"}'),
        (200, '{"code": "NoTable"}'),
        (500, "<html>oops</html>"),
        (404, '{"message": "not found"}'),
    ],
)
def test_other_failures_are_upstream_errors(status: int, body: str) -> None:
    with pytest.raises(UpstreamError):
        provider(FakeTransport(json_response(body, status=status))).route(NYC, LA, Deadline(5))


def test_rate_limit_makes_routing_unavailable() -> None:
    response = json_response("Too Many Requests", status=429, **{"Retry-After": "5"})
    with pytest.raises(UpstreamUnavailableError) as raised:
        provider(FakeTransport(response)).route(NYC, LA, Deadline(5))
    assert raised.value.retry_after == 5


def test_timeout_is_reported() -> None:
    with pytest.raises(UpstreamTimeoutError):
        provider(FakeTransport(hang(1.0))).route(NYC, LA, Deadline(0.1))


@pytest.mark.parametrize(
    "body",
    [
        "{",
        '{"code": "Ok"}',
        '{"code": "Ok", "routes": []}',
        '{"code": "Ok", "routes": ["x"]}',
        '{"code": "Ok", "routes": [{"distance": 1, "duration": 1}]}',
        '{"routes": [{"geometry": {"type": "LineString", "coordinates": [[1, 2], [3, 4]]}}]}',
        osrm_body([[1, 2], [3, 4]], distance=None),
        osrm_body([[1, 2], [3, 4]], duration=float("inf")),
        osrm_body([[1, 2], ["x", 4]]),
        osrm_body("polyline"),
        osrm_body([[1, 2], [10**400, 4]]),
    ],
)
def test_malformed_routes_are_upstream_errors(body: str) -> None:
    with pytest.raises(UpstreamError):
        provider(FakeTransport(json_response(body))).route(NYC, LA, Deadline(5))


def test_zero_length_route_is_the_same_location() -> None:
    body = osrm_body([[-100.0, 40.0], [-100.0, 40.0]], distance=0, duration=0)
    with pytest.raises(SameLocationError):
        provider(FakeTransport(json_response(body))).route(NYC, LA, Deadline(5))
