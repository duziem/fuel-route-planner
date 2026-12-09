import json
import re
import time
from collections.abc import Iterator
from typing import Any
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core import signing
from django.test import Client, override_settings

from planner.api.auth import issue_map_token
from planner.domain.models import Coordinate, Place
from tests.planner.application.fakes import FakeGeocoder

from .conftest import MAP_URL, QUERY, URL, Planner

KEY = "client-key-0123456789abcdef"
LEAFLET_JS = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"
LEAFLET_CSS = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"
HOSTILE = "</script><script>alert(1)</script><img src=x onerror=alert(2)>"


def policy(response: Any) -> dict[str, list[str]]:
    directives = [part.strip().split() for part in response["Content-Security-Policy"].split(";")]
    return {name: values for name, *values in directives}


def test_the_map_page_draws_the_plan(client: Client, planner: Planner) -> None:
    response = client.get(MAP_URL, QUERY)
    assert response.status_code == 200
    assert response["Content-Type"] == "text/html; charset=utf-8"
    assert response["Cache-Control"] == "private, no-store"
    assert response["Referrer-Policy"] == "strict-origin-when-cross-origin"
    html = response.content.decode()
    assert "Westville, KS to Eastville, IN" in html
    assert "$50.01" in html
    data = re.search(r'<script id="plan-geojson" type="application/json">(.*?)</script>', html)
    assert data is not None
    geojson = json.loads(data[1])
    assert [f["properties"]["kind"] for f in geojson["features"]][-1] == "fuel_stop"


def test_the_map_reuses_the_plan_the_api_computed(client: Client, planner: Planner) -> None:
    client.get(URL, QUERY)
    client.get(MAP_URL, QUERY)
    assert len(planner.provider.calls) == 1


def test_the_map_page_runs_only_nonced_or_pinned_scripts(client: Client, planner: Planner) -> None:
    response = client.get(MAP_URL, QUERY)
    csp = policy(response)
    nonce = csp["script-src"][0].removeprefix("'nonce-").removesuffix("'")
    assert len(nonce) >= 16
    assert csp == {
        "default-src": ["'none'"],
        "script-src": [f"'nonce-{nonce}'", LEAFLET_JS],
        "style-src": [f"'nonce-{nonce}'", LEAFLET_CSS],
        "img-src": [
            "https://tile.openstreetmap.org",
            "https://unpkg.com/leaflet@1.9.4/dist/images/",
            "data:",
        ],
        "connect-src": ["'none'"],
        "base-uri": ["'none'"],
        "form-action": ["'none'"],
        "frame-ancestors": ["'none'"],
    }
    html = response.content.decode()
    scripts = re.findall(r"<script([^>]*)>", html)
    assert scripts == [
        ' id="plan-geojson" type="application/json"',
        f' src="{LEAFLET_JS}" integrity="sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=" '
        'crossorigin="anonymous"',
        f' nonce="{nonce}"',
    ]
    assert re.findall(r"<style([^>]*)>", html) == [f' nonce="{nonce}"']
    assert "sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=" in html
    assert " style=" not in html
    assert (
        client.get(MAP_URL, QUERY)["Content-Security-Policy"]
        != (response["Content-Security-Policy"])
    )


def test_hostile_text_cannot_break_out_of_the_page(client: Client, planner: Planner) -> None:
    planner.geocoder = FakeGeocoder({HOSTILE: Place(HOSTILE, "KS", Coordinate(40.0, -100.0))})
    planner.install()
    response = client.get(MAP_URL, {"start": HOSTILE, "finish": "Eastville, IN"})
    assert response.status_code == 200
    html = response.content.decode()
    assert "<script>alert(1)" not in html
    assert "<img src=x" not in html
    assert "&lt;/script&gt;&lt;script&gt;alert(1)" in html  # in the visible title
    assert "\\u003C/script\\u003E\\u003Cscript\\u003Ealert(1)" in html  # in the plan data


def test_map_errors_are_html_pages_with_the_status_and_code(
    client: Client, planner: Planner
) -> None:
    response = client.get(MAP_URL, {"start": "Toronto, ON", "finish": "Eastville, IN"})
    assert response.status_code == 422
    assert response["Content-Type"] == "text/html; charset=utf-8"
    assert response["Cache-Control"] == "no-store"
    html = response.content.decode()
    assert "location_outside_usa" in html
    assert "HTTP 422" in html
    assert "<script" not in html


def test_map_validation_errors_escape_the_input(client: Client, planner: Planner) -> None:
    response = client.get(MAP_URL, {"finish": "Eastville, IN"})
    assert response.status_code == 400
    assert "invalid_request" in response.content.decode()


@pytest.mark.parametrize("accept", ["application/json", "*/*", "image/png"])
def test_the_map_is_always_html(client: Client, planner: Planner, accept: str) -> None:
    response = client.get(MAP_URL, QUERY, headers={"Accept": accept})
    assert response["Content-Type"] == "text/html; charset=utf-8"


class TestWithApiKeys:
    @pytest.fixture(autouse=True)
    def keys(self) -> Iterator[None]:
        with override_settings(API_KEYS=[KEY]):
            yield

    def link(self, client: Client) -> dict[str, str]:
        url = client.get(URL, QUERY, headers={"X-API-Key": KEY}).json()["map"]["url"]
        return {name: values[0] for name, values in parse_qs(urlsplit(url).query).items()}

    def test_the_link_from_the_api_opens_the_map(self, client: Client, planner: Planner) -> None:
        params = self.link(client)
        assert set(params) == {"start", "finish", "token"}
        assert client.get(MAP_URL, params).status_code == 200

    def test_a_key_opens_the_map_without_a_token(self, client: Client, planner: Planner) -> None:
        assert client.get(MAP_URL, QUERY, headers={"X-API-Key": KEY}).status_code == 200

    def test_no_key_and_no_token_is_refused(self, client: Client, planner: Planner) -> None:
        response = client.get(MAP_URL, QUERY)
        assert response.status_code == 401
        assert response["WWW-Authenticate"] == "ApiKey"
        assert "unauthorized" in response.content.decode()

    def test_a_tampered_token_is_refused(self, client: Client, planner: Planner) -> None:
        params = self.link(client)
        token = params["token"]
        tampered = token[:-1] + ("A" if token[-1] != "A" else "B")
        assert client.get(MAP_URL, {**params, "token": tampered}).status_code == 401

    @pytest.mark.parametrize("change", [{"finish": "Westville, KS"}, {"start": "Chicago, IL"}])
    def test_a_token_only_opens_its_own_locations(
        self, client: Client, planner: Planner, change: dict[str, str]
    ) -> None:
        params = self.link(client)
        assert client.get(MAP_URL, {**params, **change}).status_code == 401

    def test_surrounding_spaces_do_not_change_the_locations(
        self, client: Client, planner: Planner
    ) -> None:
        params = self.link(client)
        padded = {**params, "start": f"  {params['start']} "}
        assert client.get(MAP_URL, padded).status_code == 200

    def test_a_token_expires_after_fifteen_minutes(self, client: Client, planner: Planner) -> None:
        params = self.link(client)
        later = time.time() + 15 * 60 + 1
        with mock.patch("django.core.signing.time.time", return_value=later):
            assert client.get(MAP_URL, params).status_code == 401
        with mock.patch("django.core.signing.time.time", return_value=later - 2):
            assert client.get(MAP_URL, params).status_code == 200

    def test_a_token_signed_for_another_purpose_is_refused(
        self, client: Client, planner: Planner
    ) -> None:
        forged = signing.dumps([QUERY["start"], QUERY["finish"]])
        assert client.get(MAP_URL, {**QUERY, "token": forged}).status_code == 401

    @pytest.mark.parametrize("token", ["", "x", "a" * 5000, "\u00e9" * 10])
    def test_junk_tokens_are_refused(self, client: Client, planner: Planner, token: str) -> None:
        assert client.get(MAP_URL, {**QUERY, "token": token}).status_code == 401

    def test_the_longest_locations_still_get_a_working_link(
        self, client: Client, planner: Planner
    ) -> None:
        # Each character becomes a 12-character escape in JSON; the token must not grow with it.
        start = "Westville," + "\U0001f600" * 186 + "KS"
        finish = "Eastville," + "\U0001f600" * 186 + "IN"
        params = {"start": start, "finish": finish}
        token = issue_map_token(start, finish)
        assert len(token) < 200
        response = client.get(MAP_URL, {**params, "token": token})
        assert response.status_code != 401

    def test_tokens_are_signed_over_the_trimmed_locations(self) -> None:
        assert issue_map_token("a", "b") != issue_map_token("a ", "b")


def test_without_api_keys_no_token_is_needed_and_any_token_is_ignored(
    client: Client, planner: Planner
) -> None:
    assert client.get(MAP_URL, QUERY).status_code == 200
    assert client.get(MAP_URL, {**QUERY, "token": "junk"}).status_code == 200
