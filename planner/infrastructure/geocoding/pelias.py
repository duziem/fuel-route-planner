"""Fallback geocoding through the openrouteservice Pelias search, restricted to the US."""

import logging
from typing import Any

from planner.application.deadline import Deadline
from planner.application.errors import (
    GeocoderUnavailableError,
    UpstreamError,
    UpstreamTimeoutError,
)
from planner.domain.errors import LocationNotFoundError, OutOfRangeError
from planner.domain.models import Coordinate, Place
from planner.infrastructure.upstream import (
    UpstreamClient,
    UpstreamRequest,
    fail_for_status,
    is_success,
    malformed,
    parse_json,
)

logger = logging.getLogger(__name__)

SERVICE = "pelias"
_LAYERS = "locality,localadmin,county,address,venue,postalcode"
_STATE_CODE_LENGTH = 2
_POINT_SIZE = 2  # [lon, lat]


class PeliasGeocoder:
    def __init__(
        self, client: UpstreamClient, base_url: str, api_key: str, min_confidence: float
    ) -> None:
        self._client = client
        self._url = f"{base_url}/search"
        self._api_key = api_key
        self._min_confidence = min_confidence

    def geocode(self, text: str, state: str | None, deadline: Deadline) -> Place:
        request = UpstreamRequest(
            "GET",
            self._url,
            params={"text": text, "boundary.country": "US", "layers": _LAYERS, "size": "1"},
            headers={"Authorization": self._api_key},
        )
        try:
            response = self._client.send(request, deadline)
            if not is_success(response):
                fail_for_status(SERVICE, request, response)
            feature = _first_feature(parse_json(SERVICE, response.body))
            if feature is None:
                raise LocationNotFoundError
            return self._place(feature, text, state)
        # A rejected key or a rate limit stays UpstreamUnavailableError, with its retry hint,
        # as it is for routing.
        except (UpstreamError, UpstreamTimeoutError) as error:
            raise GeocoderUnavailableError from error

    def _place(self, feature: dict[str, Any], text: str, state: str | None) -> Place:
        properties = feature.get("properties")
        if not isinstance(properties, dict):
            raise malformed(SERVICE, "no properties")
        confidence = properties.get("confidence")
        region = properties.get("region_a")
        if (
            isinstance(confidence, bool)
            or not isinstance(confidence, int | float)
            or confidence < self._min_confidence
            # A fallback match is a broader area than the text asked for (the state, say).
            or properties.get("match_type") == "fallback"
            or properties.get("country_a", "USA") != "USA"
            or not isinstance(region, str)
            or len(region) != _STATE_CODE_LENGTH
            or (state is not None and region != state.upper())
        ):
            logger.info(
                "event=geocode_rejected confidence=%r match_type=%r region=%r",
                confidence,
                properties.get("match_type"),
                region,
            )
            raise LocationNotFoundError
        label = properties.get("label")
        return Place(label if isinstance(label, str) else text, region, _location(feature))


def _first_feature(body: object) -> dict[str, Any] | None:
    features = body.get("features") if isinstance(body, dict) else None
    if not isinstance(features, list):
        raise malformed(SERVICE, "no feature list")
    if not features:
        return None
    if not isinstance(features[0], dict):
        raise malformed(SERVICE, "feature is not an object")
    return features[0]


def _location(feature: dict[str, Any]) -> Coordinate:
    geometry = feature.get("geometry")
    coordinates = geometry.get("coordinates") if isinstance(geometry, dict) else None
    if (
        not isinstance(coordinates, list)
        or len(coordinates) != _POINT_SIZE
        or not all(
            isinstance(value, int | float) and not isinstance(value, bool) for value in coordinates
        )
    ):
        raise malformed(SERVICE, "no point geometry")
    try:
        return Coordinate(lat=float(coordinates[1]), lng=float(coordinates[0]))
    except OutOfRangeError as error:
        raise malformed(SERVICE, "point out of range") from error
