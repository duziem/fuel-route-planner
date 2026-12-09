import re
from typing import Any

import jsonschema
import pytest
import yaml
from django.test import Client, override_settings

from planner.domain.errors import RouteNotFoundError
from tests.planner.application.fakes import FakeRoutingProvider

from .conftest import QUERY, URL, Planner


def test_the_schema_is_public(client: Client) -> None:
    response = client.get("/api/schema/", headers={"X-API-Key": "stale"})
    assert response.status_code == 200
    schema = yaml.safe_load(response.content)
    assert set(schema["paths"]) == {"/api/v1/route-plan/", "/api/v1/route-plan/map/"}
    assert schema["components"]["securitySchemes"] == {
        "apiKey": {"type": "apiKey", "in": "header", "name": "X-API-Key"},
        "mapToken": {"type": "apiKey", "in": "query", "name": "token"},
    }
    # Keys are optional (off unless API_KEYS is set); the map also takes its link token.
    route_plan = schema["paths"]["/api/v1/route-plan/"]["get"]
    map_page = schema["paths"]["/api/v1/route-plan/map/"]["get"]
    assert route_plan["security"] == [{"apiKey": []}, {}]
    assert map_page["security"] == [{"apiKey": []}, {"mapToken": []}, {}]


def test_the_map_is_documented_as_html(client: Client) -> None:
    schema = yaml.safe_load(client.get("/api/schema/").content)
    responses = schema["paths"]["/api/v1/route-plan/map/"]["get"]["responses"]
    assert set(responses) == {"200", "400", "401", "422", "429", "502", "503", "504"}
    for response in responses.values():
        assert response["content"] == {"text/html": {"schema": {"type": "string"}}}


def test_the_docs_page_loads_only_local_scripts(client: Client) -> None:
    response = client.get("/api/docs/")
    assert response.status_code == 200
    assert response["Content-Security-Policy"] == (
        "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'"
    )
    html = response.content.decode()
    scripts = re.findall(r"<script([^>]*)>", html)
    assert scripts
    assert all("src=" in attributes for attributes in scripts)
    assert "unpkg" not in html
    assert "cdn" not in html.lower()


# Closing a streamed response ends the request, which checks database connections.
@pytest.mark.django_db
def test_the_docs_script_and_bundle_are_served(client: Client) -> None:
    html = client.get("/api/docs/").content.decode()
    for source in re.findall(r'<script src="([^"]+)"', html):
        response = client.get(source.replace("&amp;", "&"))
        assert response.status_code == 200
        response.close()


def _strict(schema: dict[str, Any]) -> dict[str, Any]:
    """The schema with every documented field required and no undocumented field allowed."""
    closed = dict(schema)
    if "properties" in closed:
        closed["properties"] = {name: _strict(sub) for name, sub in closed["properties"].items()}
        closed.setdefault("additionalProperties", False)
        closed["required"] = sorted(closed["properties"])
    if "items" in closed:
        closed["items"] = _strict(closed["items"])
    for combined in ("oneOf", "anyOf", "allOf"):
        if combined in closed:
            closed[combined] = [_strict(sub) for sub in closed[combined]]
    return closed


@pytest.fixture
def components(client: Client) -> dict[str, Any]:
    schema = yaml.safe_load(client.get("/api/schema/").content)
    schemas = schema["components"]["schemas"]
    return {"schemas": {name: _strict(sub) for name, sub in schemas.items()}}


def validate(body: Any, components: dict[str, Any], name: str) -> None:
    jsonschema.validate(body, {"$ref": f"#/components/schemas/{name}", "components": components})


def test_a_real_plan_matches_the_documented_schema(
    client: Client, planner: Planner, components: dict[str, Any]
) -> None:
    validate(client.get(URL, QUERY).json(), components, "RoutePlan")


def test_a_plan_without_stops_matches_the_documented_schema(
    client: Client, planner: Planner, components: dict[str, Any]
) -> None:
    planner.provider = FakeRoutingProvider()
    planner.install()
    validate(client.get(URL, QUERY).json(), components, "RoutePlan")


@pytest.mark.parametrize("query", [{}, {"start": "Toronto, ON", "finish": "Eastville, IN"}])
def test_errors_match_the_documented_schema(
    client: Client, planner: Planner, components: dict[str, Any], query: dict[str, str]
) -> None:
    response = client.get(URL, query)
    assert response.status_code in {400, 422}
    validate(response.json(), components, "Error")


def test_the_documented_example_matches_the_schema(
    client: Client, components: dict[str, Any]
) -> None:
    schema = yaml.safe_load(client.get("/api/schema/").content)
    content = schema["paths"]["/api/v1/route-plan/"]["get"]["responses"]["200"]["content"]
    (example,) = content["application/json"]["examples"].values()
    validate(example["value"], components, "RoutePlan")


def test_every_error_status_is_documented(client: Client) -> None:
    schema = yaml.safe_load(client.get("/api/schema/").content)
    responses = schema["paths"]["/api/v1/route-plan/"]["get"]["responses"]
    assert set(responses) == {"200", "400", "401", "422", "429", "502", "503", "504"}
    parameters = {p["name"]: p for p in schema["paths"]["/api/v1/route-plan/"]["get"]["parameters"]}
    assert set(parameters) == {"start", "finish"}
    assert all(p["required"] and p["in"] == "query" for p in parameters.values())
    assert parameters["start"]["schema"]["maxLength"] == 200


@override_settings(DEBUG=False)
def test_the_docs_work_without_debug(client: Client) -> None:
    assert client.get("/api/docs/").status_code == 200


def test_route_errors_from_a_cached_plan_match_the_schema(
    client: Client, planner: Planner, components: dict[str, Any]
) -> None:
    planner.provider = FakeRoutingProvider(fail=RouteNotFoundError())
    planner.install()
    for _ in range(2):
        response = client.get(URL, QUERY)
        assert response.status_code == 422
        validate(response.json(), components, "Error")


def test_the_planning_stop_cost_is_documented_as_outside_the_fuel_cost(client: Client) -> None:
    schema = yaml.safe_load(client.get("/api/schema/").content)
    assumptions = schema["components"]["schemas"]["Assumptions"]["properties"]
    description = assumptions["stop_cost_for_planning"]["description"]
    assert "not part of total_fuel_cost" in description
