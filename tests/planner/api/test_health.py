from pathlib import Path
from unittest import mock

import pytest
from django.db import OperationalError
from django.test import Client, override_settings

from planner.infrastructure.data_loading.loader import ReferenceFiles, load_reference_data
from planner.infrastructure.models import Station

pytestmark = pytest.mark.django_db

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "reference_data"
NOT_READY = {
    "error": {
        "code": "service_not_ready",
        "message": "Station data is not loaded.",
        "details": {},
    }
}


def load_fixture_data() -> None:
    load_reference_data(ReferenceFiles.in_directory(FIXTURES), strict=True)


def test_healthz_reports_not_ready_until_stations_are_loaded(client: Client) -> None:
    response = client.get("/healthz")
    assert response.status_code == 503
    assert response.json() == NOT_READY
    assert response["Cache-Control"] == "no-store"


def test_healthz_reports_the_loaded_stations(client: Client) -> None:
    load_fixture_data()
    response = client.get("/healthz")
    assert response.status_code == 200
    body = response.json()
    assert body == {"status": "ok", "stations": 6, "dataset_checksum": body["dataset_checksum"]}
    assert len(body["dataset_checksum"]) == 16
    assert response["Cache-Control"] == "no-store"


def test_healthz_becomes_ready_once_data_is_loaded_without_a_restart(client: Client) -> None:
    assert client.get("/healthz").status_code == 503
    load_fixture_data()
    assert client.get("/healthz").status_code == 200


def test_healthz_keeps_the_index_it_built_until_restart(client: Client) -> None:
    load_fixture_data()
    checksum = client.get("/healthz").json()["dataset_checksum"]
    Station.objects.filter(id=1).update(price="1.0")
    assert client.get("/healthz").json()["dataset_checksum"] == checksum


def test_healthz_reports_not_ready_when_the_database_fails(client: Client) -> None:
    with mock.patch.object(Station.objects, "order_by", side_effect=OperationalError("down")):
        response = client.get("/healthz")
    assert response.status_code == 503
    assert response.json() == NOT_READY


def test_healthz_ignores_api_key_headers(client: Client) -> None:
    response = client.get("/healthz", headers={"X-API-Key": "stale", "Authorization": "Basic x"})
    assert response.status_code == 503


def test_healthz_has_no_trailing_slash_variant(client: Client) -> None:
    assert client.get("/healthz/").status_code == 404


def test_healthz_does_not_answer_options_with_metadata(client: Client) -> None:
    assert client.options("/healthz").status_code == 405


@override_settings(SECURE_SSL_REDIRECT=True)
def test_healthz_is_never_redirected_to_https(client: Client) -> None:
    assert client.get("/healthz").status_code == 503
    assert client.get("/elsewhere").status_code == 301
