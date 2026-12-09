import json
import logging
from typing import Any

import pytest

from planner.application.deadline import Deadline
from planner.application.errors import GeocoderUnavailableError, UpstreamUnavailableError
from planner.domain.errors import LocationNotFoundError
from planner.domain.models import Coordinate, Place
from planner.infrastructure.geocoding.pelias import PeliasGeocoder
from tests.planner.infrastructure.fakes import FakeTransport, hang, json_response
from tests.planner.infrastructure.routing.conftest import API_KEY, fixture_bytes, instant_client

BASE = "https://pelias.test/pelias/v1"
WACKER = "233 S Wacker Dr, Chicago, IL"


def geocoder(transport: FakeTransport, min_confidence: float = 0.6) -> PeliasGeocoder:
    return PeliasGeocoder(instant_client("pelias")(transport), BASE, API_KEY, min_confidence)


def feature_body(**overrides: Any) -> str:
    properties = {
        "confidence": 0.9,
        "match_type": "exact",
        "region_a": "IL",
        "country_a": "USA",
        "label": "Chicago, IL, USA",
    }
    geometry = overrides.pop("geometry", {"type": "Point", "coordinates": [-87.63, 41.88]})
    properties.update(overrides)
    properties = {k: v for k, v in properties.items() if v is not None}
    feature = {"type": "Feature", "geometry": geometry, "properties": properties}
    return json.dumps({"type": "FeatureCollection", "features": [feature]})


def test_address_from_the_recorded_response() -> None:
    transport = FakeTransport(json_response(fixture_bytes("pelias/search_address.json")))
    place = geocoder(transport).geocode(WACKER, "IL", Deadline(5))
    assert place == Place(
        "233 South Wacker Drive, Central, Chicago, IL, USA", "IL", Coordinate(41.878658, -87.635868)
    )


def test_request_restricts_the_search_to_one_us_result() -> None:
    transport = FakeTransport(json_response(fixture_bytes("pelias/search_address.json")))
    geocoder(transport).geocode(WACKER, None, Deadline(5))
    [request] = transport.requests
    assert request.method == "GET"
    assert request.url == f"{BASE}/search"
    assert request.params == {
        "text": WACKER,
        "boundary.country": "US",
        "layers": "locality,localadmin,county,address,venue,postalcode",
        "size": "1",
    }
    assert request.headers["Authorization"] == API_KEY


def test_gibberish_from_the_recorded_response_is_not_found() -> None:
    transport = FakeTransport(json_response(fixture_bytes("pelias/search_gibberish.json")))
    with pytest.raises(LocationNotFoundError):
        geocoder(transport).geocode("qwxzvbn plorkt", None, Deadline(5))


@pytest.mark.parametrize(
    ("overrides", "state"),
    [
        ({"confidence": 0.59}, None),
        ({"match_type": "fallback"}, None),
        ({}, "WI"),
        ({"region_a": None}, None),
        ({"region_a": "Illinois"}, None),
        ({"country_a": "PRI", "region_a": "PR"}, None),
        ({"confidence": None}, None),
        ({"confidence": "high"}, None),
    ],
)
def test_weak_or_mismatched_results_are_not_found(
    overrides: dict[str, Any], state: str | None
) -> None:
    transport = FakeTransport(json_response(feature_body(**overrides)))
    with pytest.raises(LocationNotFoundError):
        geocoder(transport).geocode("Chicago", state, Deadline(5))


def test_confidence_at_the_threshold_and_matching_state_are_accepted() -> None:
    transport = FakeTransport(
        json_response(feature_body(confidence=0.6, match_type="interpolated"))
    )
    place = geocoder(transport).geocode("Chicago", "il", Deadline(5))
    assert place.state == "IL"
    assert place.location == Coordinate(41.88, -87.63)


def test_a_result_without_a_label_uses_the_typed_text() -> None:
    transport = FakeTransport(json_response(feature_body(label=None)))
    assert geocoder(transport).geocode("Chicago", None, Deadline(5)).name == "Chicago"


@pytest.mark.parametrize(
    "response",
    [
        json_response('{"geocoding": {"errors": ["bad"]}}', status=400),
        json_response("oops", status=500),
        json_response("not json"),
        json_response('{"features": "x"}'),
        json_response("[]"),
        json_response(feature_body(geometry={"type": "Point", "coordinates": [200, 41]})),
        json_response(feature_body(geometry={"type": "Point", "coordinates": ["a", 41]})),
        json_response(feature_body(geometry=None)),
        json_response('{"features": ["x"]}'),
        json_response(feature_body(geometry={"type": "Point", "coordinates": [10**400, 41]})),
        json_response('{"features": [{"geometry": null, "properties": "x"}]}'),
    ],
)
def test_failures_make_the_geocoder_unavailable(response: Any) -> None:
    transport = FakeTransport(response, response)
    with pytest.raises(GeocoderUnavailableError):
        geocoder(transport).geocode("Chicago", None, Deadline(5))


@pytest.mark.parametrize(("status", "retry_after"), [(401, None), (403, None), (429, 30)])
def test_rejected_or_rate_limited_calls_make_the_upstream_unavailable(
    status: int, retry_after: int | None
) -> None:
    response = json_response("{}", status=status, **{"Retry-After": "30"})
    with pytest.raises(UpstreamUnavailableError) as raised:
        geocoder(FakeTransport(response)).geocode("Chicago", None, Deadline(5))
    assert raised.value.retry_after == retry_after


def test_timeout_makes_the_geocoder_unavailable() -> None:
    with pytest.raises(GeocoderUnavailableError):
        geocoder(FakeTransport(hang(1.0))).geocode("Chicago", None, Deadline(0.1))


def test_the_key_never_appears_in_reprs_errors_or_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    transport = FakeTransport(json_response("{}", status=403))
    pelias = geocoder(transport)
    with pytest.raises(UpstreamUnavailableError) as raised:
        pelias.geocode("Chicago", None, Deadline(5))
    texts = [
        repr(pelias),
        repr(transport.requests),
        str(raised.value),
        repr(raised.value.__cause__),
    ]
    assert all(API_KEY not in text for text in [*texts, caplog.text])
