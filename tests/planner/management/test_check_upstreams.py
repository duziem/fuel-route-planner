import io

import pytest
import responses
from django.core.management import CommandError, call_command
from django.test import override_settings

from tests.planner.domain.factories import load_route_points
from tests.planner.infrastructure.routing.conftest import fixture_bytes

ORS_URL = "https://api.heigit.org/openrouteservice/v2/directions/driving-hgv/geojson"
OSRM_URL = (
    "https://router.project-osrm.org/route/v1/driving/-74.006000,40.712800;-118.243700,34.052200"
)
PELIAS_URL = "https://api.heigit.org/pelias/v1/search"


def osrm_ok() -> dict[str, object]:
    route = {
        "geometry": {
            "type": "LineString",
            "coordinates": load_route_points("route_nyc_la_hgv.json"),
        },
        "distance": 4_496_000.0,
        "duration": 179_000.0,
    }
    return {"code": "Ok", "routes": [route]}


def run() -> str:
    out = io.StringIO()
    call_command("check_upstreams", stdout=out)
    return out.getvalue()


@responses.activate
def test_reports_each_live_check() -> None:
    responses.post(ORS_URL, body=fixture_bytes("ors/route_nyc_la_hgv.json"))
    responses.get(OSRM_URL, json=osrm_ok())
    responses.get(PELIAS_URL, body=fixture_bytes("pelias/search_address.json"))
    output = run()
    assert "openrouteservice driving-hgv avoid=ferries: ok, 2775." in output
    assert "osrm driving avoid=none: ok, 2775." in output
    assert "pelias: ok, 233 South Wacker Drive" in output
    assert len(responses.calls) == 3


@responses.activate
def test_a_failing_check_fails_the_command_after_running_the_others() -> None:
    responses.post(ORS_URL, status=403, json={"error": "Access disallowed"})
    responses.get(OSRM_URL, json=osrm_ok())
    responses.get(PELIAS_URL, body=fixture_bytes("pelias/search_gibberish.json"))
    out = io.StringIO()
    with pytest.raises(CommandError, match="2 of 3 live checks failed"):
        call_command("check_upstreams", stdout=out)
    assert (
        "openrouteservice driving-hgv avoid=ferries: FAILED UpstreamUnavailableError"
        in out.getvalue()
    )
    assert "osrm driving avoid=none: ok" in out.getvalue()
    assert "pelias: FAILED LocationNotFoundError" in out.getvalue()
    assert "test-only-ors-key" not in out.getvalue()


@override_settings(ORS_API_KEY="")
@responses.activate
def test_checks_needing_a_key_are_skipped_without_one() -> None:
    responses.get(OSRM_URL, json=osrm_ok())
    output = run()
    assert "openrouteservice driving-hgv avoid=ferries: skipped, ORS_API_KEY is not set" in output
    assert "pelias: skipped, ORS_API_KEY is not set" in output
    assert len(responses.calls) == 1
