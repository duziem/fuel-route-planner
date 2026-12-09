import pytest
from django.test import Client
from rest_framework.renderers import BaseRenderer, JSONRenderer
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from planner.api.negotiation import FallbackNegotiation


class YAMLRenderer(BaseRenderer):
    media_type = "application/yaml"
    format = "yaml"


def _select(accept: str, path: str = "/") -> str:
    request = Request(APIRequestFactory().get(path, HTTP_ACCEPT=accept))
    _, media_type = FallbackNegotiation().select_renderer(request, [JSONRenderer(), YAMLRenderer()])
    return media_type


def test_an_acceptable_renderer_is_still_negotiated() -> None:
    assert _select("application/yaml") == "application/yaml"


def test_an_unacceptable_header_gets_the_first_renderer_instead_of_406() -> None:
    assert _select("text/html") == "application/json"


@pytest.mark.django_db
def test_an_unknown_format_parameter_is_ignored_instead_of_404(client: Client) -> None:
    response = client.get("/healthz?format=yaml")
    assert response.status_code == 503
    assert response["Content-Type"] == "application/json"


def test_an_explicit_format_wins_over_a_conflicting_accept_header() -> None:
    assert _select("text/html", "/?format=yaml") == "application/yaml"
