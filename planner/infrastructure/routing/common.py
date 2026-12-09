"""Response checks shared by the routing adapters."""

import json
import math
import re

from planner.domain.errors import DegenerateRouteError, Endpoint
from planner.domain.models import Route
from planner.infrastructure.upstream import malformed

# A cross-country route has ~20,000-35,000 points; far more means a broken response.
MAX_ROUTE_POINTS = 200_000
_ENDPOINTS: tuple[Endpoint, Endpoint] = ("start", "finish")
_COORDINATE_INDEX = re.compile(r"coordinate (\d+)")


def route_from_coordinates(service: str, coordinates: object) -> Route:
    """The route along a GeoJSON LineString's coordinates. Raises SameLocationError for a
    route of no length and UpstreamError for anything unusable."""
    if not isinstance(coordinates, list) or not coordinates:
        raise malformed(service, "no coordinates")
    if len(coordinates) > MAX_ROUTE_POINTS:
        raise malformed(service, "too many points")
    if len(coordinates) == 1:
        # Both ends snapped to one road point: a route of no length, like two equal points.
        coordinates = coordinates * 2
    try:
        return Route.from_points(coordinates)
    except DegenerateRouteError as error:
        raise malformed(service, "invalid coordinates") from error


def non_negative_number(service: str, value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise malformed(service, f"{name} is not a number")
    number = float(value)
    if not (math.isfinite(number) and number >= 0):
        raise malformed(service, f"{name} is out of range")
    return number


def endpoint_in(message: str) -> Endpoint | None:
    """The end a provider message refers to as "coordinate 0" or "coordinate 1"."""
    match = _COORDINATE_INDEX.search(message)
    index = int(match.group(1)) if match else None
    return _ENDPOINTS[index] if index is not None and index < len(_ENDPOINTS) else None


def json_or_none(body: bytes) -> object:
    """The JSON in an error body, or None when it is not JSON (an HTML error page)."""
    try:
        return json.loads(body)
    except ValueError, RecursionError:
        return None
