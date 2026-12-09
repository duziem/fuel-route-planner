import pytest
from django.test import Client

# The health endpoint these tests probe reads the station table.
pytestmark = pytest.mark.django_db


def test_json_responses_carry_the_restrictive_security_headers(client: Client) -> None:
    response = client.get("/healthz")
    assert response["Content-Security-Policy"] == "default-src 'none'; frame-ancestors 'none'"
    assert response["X-Frame-Options"] == "DENY"
    assert response["X-Content-Type-Options"] == "nosniff"


@pytest.mark.parametrize("accept", ["text/html", "application/xml", "image/png"])
def test_api_views_answer_json_whatever_the_accept_header(client: Client, accept: str) -> None:
    response = client.get("/healthz", headers={"Accept": accept})
    assert response.status_code == 503
    assert response["Content-Type"] == "application/json"
    assert response.json()["error"]["code"] == "service_not_ready"


def test_rejected_host_errors_still_carry_the_security_headers(client: Client) -> None:
    response = client.get("/healthz", headers={"Host": "evil.example"})
    assert response.status_code == 400
    assert response["Content-Security-Policy"] == "default-src 'none'; frame-ancestors 'none'"
    assert response["X-Frame-Options"] == "DENY"
