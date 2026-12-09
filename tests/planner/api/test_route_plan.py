import logging
from collections.abc import Iterator
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import pytest
import redis.exceptions
from django.conf import settings as django_settings
from django.core.cache import caches
from django.test import Client, override_settings

from planner.application.errors import (
    GeocoderUnavailableError,
    ServiceNotReadyError,
    UpstreamError,
    UpstreamTimeoutError,
    UpstreamUnavailableError,
)
from planner.domain.errors import (
    LocationNotRoutableError,
    RouteNotFoundError,
    RouteTooLongError,
    SameLocationError,
)
from planner.domain.models import Coordinate, Place
from tests.planner.application.fakes import CountingBudget, FakeGeocoder, FakeRoutingProvider

from .conftest import QUERY, URL, Planner

KEY = "client-key-0123456789abcdef"
OTHER_KEY = "other-key-0123456789abcdef"


def error_of(response: object) -> dict[str, object]:
    body = response.json()  # type: ignore[attr-defined]
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "details"}
    assert response["Cache-Control"] == "no-store"  # type: ignore[index]
    assert response["Content-Type"] == "application/json"  # type: ignore[index]
    error: dict[str, object] = body["error"]
    return error


def test_a_plan_with_one_hand_checked_purchase(client: Client, planner: Planner) -> None:
    response = client.get(URL, QUERY)
    assert response.status_code == 200
    assert response["Cache-Control"] == "private, no-store"
    body = response.json()
    assert body["start"] == {
        "query": "Westville, KS",
        "label": "Westville, KS",
        "lat": 40.0,
        "lng": -100.0,
        "resolved_by": "gazetteer",
    }
    assert body["route"] == {"distance_miles": 656.3, "duration_hours": 1.0}
    # 656.32 miles from a full 500-mile tank: 156.32 miles = 15.632 gal bought at the cheapest
    # station in reach ($3.199): 15.632 x 3.199 = 50.006768 -> $50.01.
    (stop,) = body["fuel_stops"]
    assert stop["station_id"] == 2
    assert stop["sequence"] == 1
    assert stop["price_per_gallon"] == "3.199"
    assert stop["gallons"] == "15.632"
    assert stop["cost"] == "50.01"
    assert stop["lat"] == 40.0
    assert stop["lng"] == -96.0
    assert 211 < stop["route_mile"] < 212.5
    assert stop["offset_miles"] < 0.5
    assert body["summary"] == {
        "total_fuel_cost": "50.01",
        "total_gallons_purchased": "15.632",
        "total_gallons_consumed": "65.632",
        "starting_fuel_gallons": "50.000",
        "stops": 1,
        "assumptions": {
            "max_range_miles": 500,
            "mpg": 10,
            "starting_fuel": "full_tank",
            "corridor_miles": 5.0,
            "station_location_precision": "city_centroid",
            "detours_to_stations_modelled": False,
            "station_countries": ["US"],
            "stop_cost_for_planning": "20.00",
        },
    }
    meta = body["meta"]
    assert meta["routing_provider"] == "fake"
    assert meta["routing_profile"] == "driving-hgv"
    assert meta["avoid"] == ["ferries"]
    assert meta["external_calls"] == 1
    assert meta["cache"] == "miss"
    assert isinstance(meta["computed_in_ms"], int)


def test_the_map_geojson_holds_the_route_the_ends_and_the_stops(
    client: Client, planner: Planner
) -> None:
    geojson = client.get(URL, QUERY).json()["map"]["geojson"]
    assert geojson["type"] == "FeatureCollection"
    kinds = [feature["properties"]["kind"] for feature in geojson["features"]]
    assert kinds == ["route", "start", "finish", "fuel_stop"]
    route, start, finish, stop = geojson["features"]
    assert route["geometry"]["type"] == "LineString"
    assert route["geometry"]["coordinates"][0] == [-100.0, 40.0]
    assert start["geometry"] == {"type": "Point", "coordinates": [-100.0, 40.0]}
    assert finish["properties"]["label"] == "Eastville, IN"
    assert stop["properties"]["sequence"] == 1
    assert stop["properties"]["cost"] == "50.01"


def test_a_repeated_request_is_answered_from_the_plan_cache(
    client: Client, planner: Planner
) -> None:
    first = client.get(URL, QUERY).json()
    second = client.get(URL, QUERY).json()
    assert second["meta"]["cache"] == "hit"
    assert second["meta"]["external_calls"] == 0
    assert len(planner.provider.calls) == 1
    for body in (first, second):
        del body["meta"]
    assert first == second


def test_a_short_trip_needs_no_fuel(client: Client, planner: Planner) -> None:
    planner.provider = FakeRoutingProvider()  # a straight line between the ends: ~53 miles
    planner.install()
    body = client.get(URL, {"start": "40.0,-100.0", "finish": "40.0,-99.0"}).json()
    assert body["fuel_stops"] == []
    assert body["summary"]["total_fuel_cost"] == "0.00"
    assert body["summary"]["total_gallons_purchased"] == "0.000"
    assert body["summary"]["stops"] == 0
    assert body["start"]["resolved_by"] == "coordinates"
    assert body["start"]["label"] == "40.0, -100.0"


def test_without_api_keys_the_map_link_needs_no_token(client: Client, planner: Planner) -> None:
    url = urlsplit(client.get(URL, QUERY).json()["map"]["url"])
    assert url.scheme == "http"
    assert url.netloc == "testserver"
    assert url.path == "/api/v1/route-plan/map/"
    assert parse_qs(url.query) == {"start": [QUERY["start"]], "finish": [QUERY["finish"]]}


@pytest.mark.parametrize(
    ("query", "field"),
    [
        ({"finish": "Eastville, IN"}, "start"),
        ({"start": "Westville, KS"}, "finish"),
        ({"start": "", "finish": "Eastville, IN"}, "start"),
        ({"start": "   ", "finish": "Eastville, IN"}, "start"),
        ({"start": "x" * 201, "finish": "Eastville, IN"}, "start"),
        ({"start": "x" * 10_000, "finish": "Eastville, IN"}, "start"),
        ({"start": "Westville\x00, KS", "finish": "Eastville, IN"}, "start"),
        ({"start": "Westville, KS", "finish": "East\x07ville, IN"}, "finish"),
        ({"start": "Westville, KS", "finish": "East\u202eville, IN"}, "finish"),
        ({"start": "Westville\u200b, KS", "finish": "Eastville, IN"}, "start"),
        ({"start": "Westville, KS", "finish": "Eastville,\nIN"}, "finish"),
        ({"start": ",", "finish": "Eastville, IN"}, "start"),
        ({"start": "Westville, KS", "finish": " , ,"}, "finish"),
    ],
)
def test_malformed_parameters_are_a_bad_request(
    client: Client, planner: Planner, query: dict[str, str], field: str
) -> None:
    response = client.get(URL, query)
    assert response.status_code == 400
    error = error_of(response)
    assert error["code"] == "invalid_request"
    assert error["details"] == {field: mock.ANY}
    assert planner.provider.calls == []


def test_two_hundred_characters_after_trimming_are_accepted(
    client: Client, planner: Planner
) -> None:
    padded = "  " + "Westville, KS".ljust(200) + "  "
    response = client.get(URL, {"start": padded, "finish": "Eastville, IN"})
    assert response.status_code == 200
    assert response.json()["start"]["query"] == "Westville, KS"


@pytest.mark.parametrize(
    ("start", "hint"),
    [("91,-100", "between -90 and 90"), ("-100.0,40.0", "swapped")],
)
def test_bad_coordinates_are_a_bad_request(
    client: Client, planner: Planner, start: str, hint: str
) -> None:
    response = client.get(URL, {"start": start, "finish": "Eastville, IN"})
    assert response.status_code == 400
    error = error_of(response)
    assert error["code"] == "invalid_request"
    (message,) = error["details"]["start"]  # type: ignore[index]
    assert hint in message
    assert hint in str(error["message"])


@pytest.mark.parametrize(
    ("start", "code"),
    [
        ("Toronto, ON", "location_outside_usa"),
        ("51.5,-0.12", "location_outside_usa"),
        ("Nowhereville, KS", "location_not_found"),
        ("somewhere over the rainbow", "unsupported_location_format"),
    ],
)
def test_locations_that_cannot_be_used_are_unprocessable(
    client: Client, planner: Planner, start: str, code: str
) -> None:
    response = client.get(URL, {"start": start, "finish": "Eastville, IN"})
    assert response.status_code == 422
    error = error_of(response)
    assert error["code"] == code
    assert error["details"] == {"end": "start"}


def test_the_finish_is_named_when_it_is_the_problem(client: Client, planner: Planner) -> None:
    response = client.get(URL, {"start": "Westville, KS", "finish": "Toronto, ON"})
    assert error_of(response)["details"] == {"end": "finish"}


def test_ends_too_close_together_are_the_same_location(client: Client, planner: Planner) -> None:
    response = client.get(URL, {"start": "40.0,-100.0", "finish": "40.0001,-100.0001"})
    assert response.status_code == 422
    error = error_of(response)
    assert error["code"] == "same_location"
    assert "0.1 mi" in str(error["message"])


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (RouteNotFoundError(), (422, "route_not_found", {})),
        (RouteTooLongError(), (422, "route_too_long", {})),
        (LocationNotRoutableError("finish"), (422, "location_not_routable", {"end": "finish"})),
        (LocationNotRoutableError(None), (422, "location_not_routable", {"end": None})),
        (SameLocationError(), (422, "same_location", {})),
        (UpstreamError("openrouteservice"), (502, "upstream_error", {})),
        (UpstreamTimeoutError("openrouteservice"), (504, "upstream_timeout", {})),
        (UpstreamUnavailableError("openrouteservice"), (503, "upstream_unavailable", {})),
    ],
)
def test_routing_outcomes_map_to_status_codes(
    client: Client, planner: Planner, failure: Exception, expected: tuple[int, str, object]
) -> None:
    status, code, details = expected
    planner.provider = FakeRoutingProvider(fail=failure)
    planner.install()
    response = client.get(URL, QUERY)
    assert response.status_code == status
    error = error_of(response)
    assert error["code"] == code
    assert error["details"] == details
    assert "Retry-After" not in response


def test_an_infeasible_plan_reports_the_gap(client: Client, planner: Planner) -> None:
    planner.stations = []
    planner.install()
    response = client.get(URL, QUERY)
    assert response.status_code == 422
    error = error_of(response)
    assert error["code"] == "no_feasible_fuel_plan"
    assert error["details"] == {"gap_start_mile": 0.0, "gap_end_mile": 656.32}


def test_a_spent_routing_budget_asks_the_client_to_retry_later(
    client: Client, planner: Planner
) -> None:
    planner.directions_budget = CountingBudget(limit=0, retry_after=42)
    planner.install()
    response = client.get(URL, QUERY)
    assert response.status_code == 503
    assert response["Retry-After"] == "42"
    error = error_of(response)
    assert error["code"] == "upstream_unavailable"
    assert error["details"] == {"retry_after_seconds": 42}


def test_a_spent_geocoding_budget_asks_the_client_to_retry_later(
    client: Client, planner: Planner
) -> None:
    planner.geocoder = FakeGeocoder()
    planner.geocode_budget = CountingBudget(limit=0, retry_after=7)
    planner.install()
    response = client.get(URL, {"start": "somewhere", "finish": "Eastville, IN"})
    assert response.status_code == 503
    assert response["Retry-After"] == "7"


def test_a_failing_geocoder_suggests_the_offline_forms(client: Client, planner: Planner) -> None:
    planner.geocoder = FakeGeocoder(fail=GeocoderUnavailableError())
    planner.install()
    response = client.get(URL, {"start": "somewhere", "finish": "Eastville, IN"})
    assert response.status_code == 503
    error = error_of(response)
    assert error["code"] == "geocoder_unavailable"
    assert "City, ST" in str(error["message"])


def test_missing_station_data_is_service_not_ready(client: Client, planner: Planner) -> None:
    with mock.patch.object(
        type(planner.install().stations), "get", side_effect=ServiceNotReadyError
    ):
        response = client.get(URL, QUERY)
    assert response.status_code == 503
    assert error_of(response)["code"] == "service_not_ready"


def test_unexpected_failures_leak_nothing(
    client: Client, planner: Planner, caplog: pytest.LogCaptureFixture
) -> None:
    planner.provider = FakeRoutingProvider(fail=KeyError("secret internals"))
    planner.install()
    response = client.get(URL, QUERY)
    assert response.status_code == 500
    error = error_of(response)
    assert error == {"code": "internal_error", "message": "Internal server error.", "details": {}}
    assert "secret internals" not in response.content.decode()
    assert any(record.levelno == logging.ERROR for record in caplog.records)


def test_other_methods_are_not_allowed(client: Client, planner: Planner) -> None:
    response = client.post(URL, QUERY)
    assert response.status_code == 405
    assert error_of(response)["code"] == "method_not_allowed"


def test_unknown_paths_answer_with_the_error_envelope(client: Client) -> None:
    response = client.get("/api/v1/nowhere/")
    assert response.status_code == 404
    assert error_of(response)["code"] == "not_found"


def test_the_canonical_url_ends_with_a_slash(client: Client, planner: Planner) -> None:
    response = client.get("/api/v1/route-plan", QUERY)
    assert response.status_code == 301
    assert urlsplit(response["Location"]).path == URL


@pytest.mark.parametrize("accept", ["text/html", "application/xml", "*/*"])
def test_the_api_always_answers_json(client: Client, planner: Planner, accept: str) -> None:
    response = client.get(URL, QUERY, headers={"Accept": accept})
    assert response.status_code == 200
    assert response["Content-Type"] == "application/json"


def test_unicode_input_is_echoed_back(client: Client, planner: Planner) -> None:
    planner.places = [*planner.places, Place("Cañon City", "CO", Coordinate(38.44, -105.24))]
    planner.install()
    body = client.get(URL, {"start": "Cañon City, CO", "finish": "Westville, KS"}).json()
    assert body["start"]["query"] == "Cañon City, CO"
    assert body["start"]["label"] == "Cañon City, CO"


def test_every_response_carries_a_request_id(client: Client, planner: Planner) -> None:
    ok = client.get(URL, QUERY)
    bad = client.get(URL)
    assert len(ok["X-Request-ID"]) == 32
    assert ok["X-Request-ID"] != bad["X-Request-ID"]


def test_one_log_line_per_request(
    client: Client, planner: Planner, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="planner.api")
    response = client.get(URL, QUERY)
    (line,) = [r.getMessage() for r in caplog.records if r.name == "planner.api.views"]
    assert line.startswith("event=request ")
    assert f"request_id={response['X-Request-ID']}" in line
    for part in (
        "status=200",
        "start=40.0000,-100.0000",
        "finish=40.0000,-87.6000",
        "resolved_by=gazetteer/gazetteer",
        "provider=fake",
        "logical_calls=1",
        "http_attempts=0",
        "cache=miss",
        "stops=1",
        "duration_ms=",
    ):
        assert part in line


def test_failed_requests_are_logged_too(
    client: Client, planner: Planner, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="planner.api")
    client.get(URL, {"start": "Toronto, ON", "finish": "Eastville, IN"})
    (line,) = [r.getMessage() for r in caplog.records if r.name == "planner.api.views"]
    assert "status=422" in line
    assert "error=location_outside_usa" in line
    assert "logical_calls=0" in line


class TestApiKeys:
    @pytest.fixture(autouse=True)
    def keys(self) -> Iterator[None]:
        with override_settings(API_KEYS=[KEY]):
            yield

    def test_a_missing_key_is_refused_with_a_challenge(
        self, client: Client, planner: Planner
    ) -> None:
        response = client.get(URL, QUERY)
        assert response.status_code == 401
        assert response["WWW-Authenticate"] == "ApiKey"
        assert error_of(response)["code"] == "unauthorized"
        assert planner.provider.calls == []

    @pytest.mark.parametrize("supplied", ["wrong", "", KEY[:-1], KEY + "x", KEY.upper(), " " + KEY])
    def test_a_wrong_key_is_refused(self, client: Client, planner: Planner, supplied: str) -> None:
        response = client.get(URL, QUERY, headers={"X-API-Key": supplied})
        assert response.status_code == 401
        assert response["WWW-Authenticate"] == "ApiKey"
        assert error_of(response)["code"] == "unauthorized"

    def test_a_valid_key_is_accepted(self, client: Client, planner: Planner) -> None:
        response = client.get(URL, QUERY, headers={"X-API-Key": KEY})
        assert response.status_code == 200

    def test_the_key_is_not_accepted_in_the_query_string(
        self, client: Client, planner: Planner
    ) -> None:
        assert client.get(URL, {**QUERY, "api_key": KEY}).status_code == 401

    def test_a_map_token_does_not_open_the_json_api(self, client: Client, planner: Planner) -> None:
        map_url = client.get(URL, QUERY, headers={"X-API-Key": KEY}).json()["map"]["url"]
        token = parse_qs(urlsplit(map_url).query)["token"][0]
        assert client.get(URL, {**QUERY, "token": token}).status_code == 401


def test_without_configured_keys_any_key_header_is_ignored(
    client: Client, planner: Planner
) -> None:
    response = client.get(URL, QUERY, headers={"X-API-Key": "stale"})
    assert response.status_code == 200


class TestThrottling:
    @pytest.fixture(autouse=True)
    def rate(self) -> Iterator[None]:
        with override_settings(ROUTE_PLAN_THROTTLE_RATE="2/min"):
            yield

    def test_clients_over_the_rate_are_told_when_to_retry(
        self, client: Client, planner: Planner
    ) -> None:
        for _ in range(2):
            assert client.get(URL, QUERY).status_code == 200
        response = client.get(URL, QUERY)
        assert response.status_code == 429
        assert error_of(response)["code"] == "rate_limited"
        assert 1 <= int(response["Retry-After"]) <= 60

    def test_errors_count_against_the_rate(self, client: Client, planner: Planner) -> None:
        client.get(URL)
        client.get(URL)
        assert client.get(URL, QUERY).status_code == 429

    def test_forwarded_addresses_are_ignored_without_proxies(
        self, client: Client, planner: Planner
    ) -> None:
        for spoofed in ("10.0.0.1", "10.0.0.2", "10.0.0.3"):
            response = client.get(URL, QUERY, headers={"X-Forwarded-For": spoofed})
        assert response.status_code == 429

    def test_behind_a_proxy_clients_are_told_apart_by_forwarded_address(
        self, client: Client, planner: Planner
    ) -> None:
        one_proxy = {**django_settings.REST_FRAMEWORK, "NUM_PROXIES": 1}
        with override_settings(REST_FRAMEWORK=one_proxy):
            for _ in range(2):
                client.get(URL, QUERY, headers={"X-Forwarded-For": "203.0.113.1"})
            other = client.get(URL, QUERY, headers={"X-Forwarded-For": "203.0.113.2"})
            same = client.get(URL, QUERY, headers={"X-Forwarded-For": "203.0.113.1"})
        assert other.status_code == 200
        assert same.status_code == 429

    @override_settings(API_KEYS=[KEY, OTHER_KEY])
    def test_each_api_key_has_its_own_rate(self, client: Client, planner: Planner) -> None:
        for _ in range(2):
            client.get(URL, QUERY, headers={"X-API-Key": KEY})
        assert client.get(URL, QUERY, headers={"X-API-Key": KEY}).status_code == 429
        assert client.get(URL, QUERY, headers={"X-API-Key": OTHER_KEY}).status_code == 200

    def test_throttle_history_never_touches_the_budget_counters(
        self, client: Client, planner: Planner
    ) -> None:
        caches["counters"].clear()
        client.get(URL, QUERY)
        assert len(caches["counters"]._cache) == 0  # type: ignore[attr-defined]
        assert len(caches["throttles"]._cache) == 1  # type: ignore[attr-defined]

    def test_a_failing_throttle_store_lets_requests_through(
        self, client: Client, planner: Planner, caplog: pytest.LogCaptureFixture
    ) -> None:
        down = redis.exceptions.ConnectionError("down")
        with mock.patch.object(type(caches["throttles"]), "get", side_effect=down):
            statuses = [client.get(URL, QUERY).status_code for _ in range(3)]
        assert statuses == [200, 200, 200]
        warnings = [r for r in caplog.records if "throttle_store_unavailable" in r.getMessage()]
        assert warnings
        assert all(r.levelno == logging.WARNING for r in warnings)
