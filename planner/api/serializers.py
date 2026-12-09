"""Request validation, and the response shapes documented in the OpenAPI schema.

Responses are built by `planner.api.presenters`; the serializers below describe them for the
schema (a test checks real responses against it).
"""

import unicodedata
from typing import Any

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

MAX_LOCATION_LENGTH = 200
# Control, format (zero-width, bidirectional overrides) and surrogate characters.
_REFUSED_CATEGORIES = frozenset({"Cc", "Cf", "Cs"})
_REFUSED_MESSAGE = "Control and formatting characters are not allowed."


class LocationField(serializers.CharField):
    def __init__(self, **kwargs: Any) -> None:
        super().__init__(max_length=MAX_LOCATION_LENGTH, trim_whitespace=True, **kwargs)

    def to_internal_value(self, data: Any) -> str:
        value: str = super().to_internal_value(data)
        if any(unicodedata.category(character) in _REFUSED_CATEGORIES for character in value):
            raise serializers.ValidationError(_REFUSED_MESSAGE)
        return value


_LOCATION_HELP = (
    "'lat,lng' in decimal degrees, 'City, ST', 'City, State Name', or other text (an address, "
    "a ZIP), which needs the fallback geocoder. A trailing ', USA' and a ZIP after the state are "
    "ignored. Must be within the 50 US states or DC."
)


class RoutePlanQuerySerializer(serializers.Serializer[dict[str, str]]):
    start = LocationField(help_text=_LOCATION_HELP)
    finish = LocationField(help_text=_LOCATION_HELP)


class MapQuerySerializer(RoutePlanQuerySerializer):
    token = serializers.CharField(
        required=False,
        help_text="Signed link token from `map.url`; required only when API keys are enabled "
        "and no X-API-Key header is sent. Valid for 15 minutes, for these exact locations.",
    )


class ResolvedLocationSerializer(serializers.Serializer[dict[str, Any]]):
    query = serializers.CharField(help_text="The location as sent, trimmed.")
    # A field named like Field.label; the serializer moves declared fields out of the class.
    label = serializers.CharField(help_text="What the location was understood as.")  # type: ignore[assignment]
    lat = serializers.FloatField()
    lng = serializers.FloatField()
    resolved_by = serializers.ChoiceField(choices=["coordinates", "gazetteer", "geocoder"])


class RouteSerializer(serializers.Serializer[dict[str, Any]]):
    distance_miles = serializers.FloatField(help_text="Measured along the route geometry.")
    duration_hours = serializers.FloatField(help_text="As estimated by the routing provider.")


class FuelStopSerializer(serializers.Serializer[dict[str, Any]]):
    sequence = serializers.IntegerField()
    station_id = serializers.IntegerField(help_text="OPIS truck stop id.")
    name = serializers.CharField()
    address = serializers.CharField()
    city = serializers.CharField()
    state = serializers.CharField()
    lat = serializers.FloatField(help_text="Town centre of the station's city.")
    lng = serializers.FloatField()
    route_mile = serializers.FloatField(help_text="Distance from the start along the route.")
    offset_miles = serializers.FloatField(help_text="Distance from the route (not charged).")
    price_per_gallon = serializers.CharField(help_text="Decimal string, full precision.")
    gallons = serializers.CharField(help_text="Decimal string, 3 decimals.")
    cost = serializers.CharField(help_text="Decimal string in USD, 2 decimals.")


class AssumptionsSerializer(serializers.Serializer[dict[str, Any]]):
    max_range_miles = serializers.IntegerField()
    mpg = serializers.IntegerField()
    starting_fuel = serializers.ChoiceField(choices=["full_tank"])
    corridor_miles = serializers.FloatField()
    station_location_precision = serializers.ChoiceField(choices=["city_centroid"])
    detours_to_stations_modelled = serializers.BooleanField()
    station_countries = serializers.ListField(child=serializers.CharField())
    stop_cost_for_planning = serializers.CharField(
        help_text=(
            "Decimal string in USD. Charged per stop only to choose the plan, so a stop is "
            "added only when it saves more fuel money than this; not part of total_fuel_cost."
        )
    )


class SummarySerializer(serializers.Serializer[dict[str, Any]]):
    total_fuel_cost = serializers.CharField(
        help_text="Sum of the fuel stops' costs, USD; excludes stop_cost_for_planning."
    )
    total_gallons_purchased = serializers.CharField()
    total_gallons_consumed = serializers.CharField(help_text="Route miles / 10 mpg.")
    starting_fuel_gallons = serializers.CharField(help_text="A full 50-gallon tank.")
    stops = serializers.IntegerField()
    assumptions = AssumptionsSerializer()


_POSITION = {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}
_FEATURE_COLLECTION = {
    "type": "object",
    "description": "GeoJSON FeatureCollection: the route LineString, then Points for the start, "
    "the finish and each fuel stop; `properties.kind` tells them apart.",
    "properties": {
        "type": {"type": "string", "enum": ["FeatureCollection"]},
        "features": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": ["Feature"]},
                    "geometry": {
                        "type": "object",
                        "properties": {
                            "type": {"type": "string", "enum": ["LineString", "Point"]},
                            "coordinates": {
                                "oneOf": [_POSITION, {"type": "array", "items": _POSITION}]
                            },
                        },
                        "required": ["type", "coordinates"],
                    },
                    "properties": {
                        "type": "object",
                        "properties": {
                            "kind": {
                                "type": "string",
                                "enum": ["route", "start", "finish", "fuel_stop"],
                            }
                        },
                        "required": ["kind"],
                        "additionalProperties": True,
                    },
                },
                "required": ["type", "geometry", "properties"],
            },
        },
    },
    "required": ["type", "features"],
}


@extend_schema_field(_FEATURE_COLLECTION)
class GeoJsonField(serializers.JSONField):
    pass


class MapSerializer(serializers.Serializer[dict[str, Any]]):
    url = serializers.URLField(help_text="HTML map of this plan.")
    geojson = GeoJsonField()


class MetaSerializer(serializers.Serializer[dict[str, Any]]):
    routing_provider = serializers.CharField()
    routing_profile = serializers.CharField()
    avoid = serializers.ListField(child=serializers.CharField())
    external_calls = serializers.IntegerField(
        help_text="Routing and geocoding calls this request made: 0 when the plan came from the "
        "cache and no location needed a geocode."
    )
    cache = serializers.ChoiceField(choices=["hit", "miss"])
    computed_in_ms = serializers.IntegerField()


class RoutePlanSerializer(serializers.Serializer[dict[str, Any]]):
    start = ResolvedLocationSerializer()
    finish = ResolvedLocationSerializer()
    route = RouteSerializer()
    fuel_stops = FuelStopSerializer(many=True)
    summary = SummarySerializer()
    map = MapSerializer()
    meta = MetaSerializer()


class ErrorBodySerializer(serializers.Serializer[dict[str, Any]]):
    code = serializers.CharField()
    message = serializers.CharField()
    details = serializers.DictField(help_text="Depends on the code; may be empty.")


class ErrorSerializer(serializers.Serializer[dict[str, Any]]):
    error = ErrorBodySerializer()
