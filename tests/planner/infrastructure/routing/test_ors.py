import json
import logging

import pytest

from planner.application.deadline import Deadline
from planner.application.errors import (
    UpstreamError,
    UpstreamTimeoutError,
    UpstreamUnavailableError,
)
from planner.application.ports import RoutingProfile
from planner.domain.errors import (
    LocationNotRoutableError,
    RouteNotFoundError,
    RouteTooLongError,
    SameLocationError,
)
from planner.domain.models import Coordinate
from planner.infrastructure.routing.common import MAX_ROUTE_POINTS
from planner.infrastructure.routing.ors import OrsRoutingProvider
from tests.planner.infrastructure.fakes import FakeResponse, FakeTransport, hang, json_response
from tests.planner.infrastructure.routing.conftest import API_KEY, fixture_bytes, instant_client

NYC = Coordinate(40.7128, -74.006)
LA = Coordinate(34.0522, -118.2437)
BASE = "https://ors.test/openrouteservice"


def provider(transport: FakeTransport, radius: int = 5000) -> OrsRoutingProvider:
    return OrsRoutingProvider(instant_client("openrouteservice")(transport), BASE, API_KEY, radius)


def route_body(coordinates: object, summary: object = None) -> str:
    feature = {
        "type": "Feature",
        "geometry": {"type": "LineString", "coordinates": coordinates},
        "properties": {
            "summary": {"distance": 1000.0, "duration": 60.0} if summary is None else summary
        },
    }
    return json.dumps({"type": "FeatureCollection", "features": [feature]})


def ors_error(code: int, message: str, status: int) -> FakeResponse:
    return json_response(json.dumps({"error": {"code": code, "message": message}}), status=status)


def test_profile_is_hgv_avoiding_ferries() -> None:
    assert provider(FakeTransport(), radius=3000).profile == RoutingProfile(
        "openrouteservice", "driving-hgv", ("ferries",), 3000
    )


def test_cross_country_route_from_the_recorded_response() -> None:
    transport = FakeTransport(json_response(fixture_bytes("ors/route_nyc_la_hgv.json")))
    result = provider(transport).route(NYC, LA, Deadline(5))
    assert result.route.length_miles == pytest.approx(2775.6, abs=0.5)
    assert result.provider_distance_metres == 4466837.8
    assert result.duration_seconds == 190794.0


def test_request_matches_the_verified_parameters() -> None:
    transport = FakeTransport(json_response(fixture_bytes("ors/route_nyc_la_hgv.json")))
    provider(transport, radius=4000).route(NYC, LA, Deadline(5))
    [request] = transport.requests
    assert request.method == "POST"
    assert request.url == f"{BASE}/v2/directions/driving-hgv/geojson"
    assert request.json == {
        "coordinates": [[-74.006, 40.7128], [-118.2437, 34.0522]],
        "radiuses": [4000, 4000],
        "options": {"avoid_features": ["ferries"]},
        "instructions": False,
    }
    assert request.headers["Authorization"] == API_KEY
    assert "application/geo+json" in request.headers["Accept"]


def test_no_road_near_the_start_from_the_recorded_response() -> None:
    body = fixture_bytes("ors/error_2010_point_not_found.json")
    with pytest.raises(LocationNotRoutableError) as raised:
        provider(FakeTransport(json_response(body, status=404))).route(NYC, LA, Deadline(5))
    assert raised.value.end == "start"


@pytest.mark.parametrize(
    ("message", "end"),
    [
        (
            "Could not find routable point within a radius of 5000.0 meters of "
            "specified coordinate 1: -1 2.",
            "finish",
        ),
        ("Could not find routable point.", None),
        ("... specified coordinate 7: ...", None),
    ],
)
def test_no_road_names_the_end_when_known(message: str, end: str | None) -> None:
    with pytest.raises(LocationNotRoutableError) as raised:
        provider(FakeTransport(ors_error(2010, message, 404))).route(NYC, LA, Deadline(5))
    assert raised.value.end == end


def test_no_route_from_the_recorded_response() -> None:
    body = fixture_bytes("ors/error_2009_route_not_found.json")
    with pytest.raises(RouteNotFoundError):
        provider(FakeTransport(json_response(body, status=404))).route(NYC, LA, Deadline(5))


def test_distance_limit_from_the_recorded_response() -> None:
    body = fixture_bytes("ors/error_2004_distance_limit.json")
    with pytest.raises(RouteTooLongError):
        provider(FakeTransport(json_response(body, status=400))).route(NYC, LA, Deadline(5))


def test_other_limits_are_upstream_errors_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    response = ors_error(2004, "Dynamic weighting limit of 100 km exceeded.", 400)
    with pytest.raises(UpstreamError):
        provider(FakeTransport(response)).route(NYC, LA, Deadline(5))
    assert any(r.levelno == logging.ERROR and "code=2004" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("status", [401, 403])
def test_rejected_key_makes_routing_unavailable(status: int) -> None:
    body = json.dumps({"error": "Access to this API has been disallowed"})
    with pytest.raises(UpstreamUnavailableError):
        provider(FakeTransport(json_response(body, status=status))).route(NYC, LA, Deadline(5))


def test_rate_limit_makes_routing_unavailable_with_the_hint() -> None:
    response = json_response(
        '{"error": "Rate limit exceeded"}', status=429, **{"Retry-After": "20"}
    )
    with pytest.raises(UpstreamUnavailableError) as raised:
        provider(FakeTransport(response)).route(NYC, LA, Deadline(5))
    assert raised.value.retry_after == 20


def test_moved_host_is_an_upstream_error_naming_the_host(caplog: pytest.LogCaptureFixture) -> None:
    response = json_response("<html>Gone</html>", status=410)
    with pytest.raises(UpstreamError):
        provider(FakeTransport(response)).route(NYC, LA, Deadline(5))
    assert "host=ors.test" in caplog.text


@pytest.mark.parametrize("status", [500, 502])
def test_server_errors_are_upstream_errors(status: int) -> None:
    transport = FakeTransport(*[json_response("oops", status=status)] * 2)
    with pytest.raises(UpstreamError):
        provider(transport).route(NYC, LA, Deadline(5))


def test_timeout_is_reported() -> None:
    with pytest.raises(UpstreamTimeoutError):
        provider(FakeTransport(hang(1.0))).route(NYC, LA, Deadline(0.1))


@pytest.mark.parametrize(
    "body",
    [
        "not json",
        "[]",
        '{"features": []}',
        '{"features": "x"}',
        '{"features": [{"properties": {}}]}',
        '{"features": [{"geometry": {"type": "Point", "coordinates": [1, 2]}}]}',
        route_body([]),
        route_body([[1, 2], ["a", 3]]),
        route_body([[1, 2], [3, 4, 5]]),
        route_body([[1, 2], [181, 4]]),
        route_body([["1.5", "2"], ["3", "4"]]),
        route_body([[1, 2], [3, 4]], summary={"distance": 10**400, "duration": 5.0}),
        route_body([[1, 2], [3, 4]], summary={"distance": 5.0}),
        route_body([[1, 2], [3, 4]], summary={"distance": -1.0, "duration": 5.0}),
        route_body([[1, 2], [3, 4]], summary={"distance": "5", "duration": 5.0}),
        route_body([[1, 2], [3, 4]], summary={"distance": True, "duration": 5.0}),
        route_body([[1, 2], [3, 4]], summary="x"),
        '{"features": [{"geometry": {"type": "LineString", "coordinates": [[1, 2], [3, 4]]}}]}',
    ],
)
def test_malformed_routes_are_upstream_errors(body: str) -> None:
    with pytest.raises(UpstreamError):
        provider(FakeTransport(json_response(body))).route(NYC, LA, Deadline(5))


def test_too_many_points_is_an_upstream_error() -> None:
    points = [[-100.0 + i * 1e-5, 40.0] for i in range(MAX_ROUTE_POINTS + 1)]
    with pytest.raises(UpstreamError):
        provider(FakeTransport(json_response(route_body(points)))).route(NYC, LA, Deadline(5))


@pytest.mark.parametrize("points", [[[-100.0, 40.0], [-100.0, 40.0]], [[-100.0, 40.0]]])
def test_zero_length_route_after_snapping_is_the_same_location(points: list[list[float]]) -> None:
    body = route_body(points, summary={})
    with pytest.raises(SameLocationError):
        provider(FakeTransport(json_response(body))).route(NYC, LA, Deadline(5))


def test_the_key_never_appears_in_reprs_errors_or_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    transport = FakeTransport(
        json_response("{}", status=403),
        json_response("oops", status=500),
        json_response(fixture_bytes("ors/route_nyc_la_hgv.json")),
    )
    ors = provider(transport)
    texts = [repr(ors), repr(transport.requests)]
    for _ in range(2):
        with pytest.raises((UpstreamUnavailableError, UpstreamError)) as raised:
            ors.route(NYC, LA, Deadline(5))
        texts += [str(raised.value), repr(raised.value), repr(raised.value.__cause__)]
    ors.route(NYC, LA, Deadline(5))
    texts += [repr(transport.requests), caplog.text]
    assert all(API_KEY not in text for text in texts)
