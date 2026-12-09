from django.test import Client, override_settings


def test_healthz_reports_not_ready_until_stations_are_loaded(client: Client) -> None:
    response = client.get("/healthz")
    assert response.status_code == 503
    assert response.json() == {
        "error": {
            "code": "service_not_ready",
            "message": "Station data is not loaded.",
            "details": {},
        }
    }
    assert response["Cache-Control"] == "no-store"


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
