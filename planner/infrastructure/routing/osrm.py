"""OSRM directions (the public demo server needs no key). The demo server offers only the car
profile and rejects every `exclude` value, so ferries cannot be avoided here."""

import logging
from typing import Any, NoReturn

from planner.application.deadline import Deadline
from planner.application.ports import RouteResult, RoutingProfile
from planner.domain.errors import LocationNotRoutableError, RouteNotFoundError
from planner.domain.models import Coordinate
from planner.infrastructure.routing.common import (
    endpoint_in,
    json_or_none,
    non_negative_number,
    route_from_coordinates,
)
from planner.infrastructure.upstream import (
    UpstreamClient,
    UpstreamRequest,
    UpstreamResponse,
    fail_for_status,
    is_success,
    malformed,
    parse_json,
)

logger = logging.getLogger(__name__)

SERVICE = "osrm"
_PROFILE = "driving"


class OsrmRoutingProvider:
    def __init__(self, client: UpstreamClient, base_url: str, snap_radius_metres: int) -> None:
        self._client = client
        self._base_url = base_url
        self._profile = RoutingProfile(SERVICE, _PROFILE, (), snap_radius_metres)

    @property
    def profile(self) -> RoutingProfile:
        return self._profile

    def route(self, start: Coordinate, finish: Coordinate, deadline: Deadline) -> RouteResult:
        radius = self._profile.snap_radius_metres
        ends = ";".join(f"{end.lng:.6f},{end.lat:.6f}" for end in (start, finish))
        request = UpstreamRequest(
            "GET",
            f"{self._base_url}/route/v1/{_PROFILE}/{ends}",
            params={
                "overview": "full",
                "geometries": "geojson",
                "radiuses": f"{radius};{radius}",
                "steps": "false",
                "alternatives": "false",
            },
        )
        response = self._client.send(request, deadline)
        if not is_success(response):
            _raise_for_error(request, response)
        return _parse(parse_json(SERVICE, response.body))


def _raise_for_error(request: UpstreamRequest, response: UpstreamResponse) -> NoReturn:
    body = json_or_none(response.body)
    code = body.get("code") if isinstance(body, dict) else None
    message = str(body.get("message", "")) if isinstance(body, dict) else ""
    if code == "NoSegment":
        raise LocationNotRoutableError(endpoint_in(message))
    if code == "NoRoute":
        raise RouteNotFoundError
    if code is not None:
        logger.error("event=osrm_error code=%r status=%d", code, response.status)
    fail_for_status(SERVICE, request, response)


def _parse(body: object) -> RouteResult:
    if not isinstance(body, dict) or body.get("code") != "Ok":
        code = body.get("code") if isinstance(body, dict) else None
        raise malformed(SERVICE, f"code {code!r}")
    route = _first_route(body)
    geometry = route.get("geometry")
    if not isinstance(geometry, dict):
        raise malformed(SERVICE, "no geometry")
    return RouteResult(
        route=route_from_coordinates(SERVICE, geometry.get("coordinates")),
        provider_distance_metres=non_negative_number(SERVICE, route.get("distance"), "distance"),
        duration_seconds=non_negative_number(SERVICE, route.get("duration"), "duration"),
    )


def _first_route(body: dict[str, Any]) -> dict[str, Any]:
    routes = body.get("routes")
    if not isinstance(routes, list) or not routes or not isinstance(routes[0], dict):
        raise malformed(SERVICE, "no route")
    return routes[0]
