"""openrouteservice directions for heavy goods vehicles, avoiding ferries."""

import logging
from typing import Any, NoReturn

from planner.application.deadline import Deadline
from planner.application.ports import RouteResult, RoutingProfile
from planner.domain.errors import LocationNotRoutableError, RouteNotFoundError, RouteTooLongError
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

SERVICE = "openrouteservice"
_PROFILE = "driving-hgv"
_AVOID = ("ferries",)
_ROUTE_NOT_FOUND = 2009
_POINT_NOT_FOUND = 2010
_LIMIT_EXCEEDED = 2004
# 2004 covers every server limit; only this one means the route itself is too long.
_DISTANCE_LIMIT = "approximated route distance must not be greater than"


class OrsRoutingProvider:
    def __init__(
        self, client: UpstreamClient, base_url: str, api_key: str, snap_radius_metres: int
    ) -> None:
        self._client = client
        self._url = f"{base_url}/v2/directions/{_PROFILE}/geojson"
        self._api_key = api_key
        self._profile = RoutingProfile(SERVICE, _PROFILE, _AVOID, snap_radius_metres)

    @property
    def profile(self) -> RoutingProfile:
        return self._profile

    def route(self, start: Coordinate, finish: Coordinate, deadline: Deadline) -> RouteResult:
        radius = self._profile.snap_radius_metres
        request = UpstreamRequest(
            "POST",
            self._url,
            json={
                "coordinates": [[start.lng, start.lat], [finish.lng, finish.lat]],
                "radiuses": [radius, radius],
                "options": {"avoid_features": list(_AVOID)},
                "instructions": False,
            },
            headers={
                "Authorization": self._api_key,
                "Accept": "application/geo+json, application/json",
            },
        )
        response = self._client.send(request, deadline)
        if not is_success(response):
            _raise_for_error(request, response)
        return _parse(parse_json(SERVICE, response.body))


def _raise_for_error(request: UpstreamRequest, response: UpstreamResponse) -> NoReturn:
    # ORS puts its own error code in the body whatever the HTTP status (2010 comes as a 404).
    body = json_or_none(response.body)
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict) and isinstance(error.get("code"), int):
        code: int = error["code"]
        message = str(error.get("message", ""))
        if code == _ROUTE_NOT_FOUND:
            raise RouteNotFoundError
        if code == _POINT_NOT_FOUND:
            raise LocationNotRoutableError(endpoint_in(message))
        if code == _LIMIT_EXCEEDED and _DISTANCE_LIMIT in message:
            raise RouteTooLongError
        logger.error(
            "event=ors_error code=%d status=%d message=%r", code, response.status, message[:200]
        )
    fail_for_status(SERVICE, request, response)


def _parse(body: object) -> RouteResult:
    feature = _first_feature(body)
    geometry = feature.get("geometry")
    if not isinstance(geometry, dict) or geometry.get("type") != "LineString":
        raise malformed(SERVICE, "no LineString geometry")
    route = route_from_coordinates(SERVICE, geometry.get("coordinates"))
    properties = feature.get("properties")
    summary = properties.get("summary") if isinstance(properties, dict) else None
    if not isinstance(summary, dict):
        raise malformed(SERVICE, "no summary")
    return RouteResult(
        route=route,
        provider_distance_metres=non_negative_number(SERVICE, summary.get("distance"), "distance"),
        duration_seconds=non_negative_number(SERVICE, summary.get("duration"), "duration"),
    )


def _first_feature(body: object) -> dict[str, Any]:
    features = body.get("features") if isinstance(body, dict) else None
    if not isinstance(features, list) or not features or not isinstance(features[0], dict):
        raise malformed(SERVICE, "no route feature")
    return features[0]
