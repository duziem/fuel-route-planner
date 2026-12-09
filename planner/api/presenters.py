"""Response bodies built from a plan result. Money and gallons are decimal strings."""

from typing import Any

from planner.application.locations import ResolvedLocation
from planner.application.plan_route import PlanResult
from planner.domain.constants import MAX_RANGE_MILES, MILES_PER_GALLON, STOP_COST
from planner.domain.models import FuelStop
from planner.domain.money import format_price

_SECONDS_PER_HOUR = 3600
# ~1 m for map coordinates and ~0.1 m for points: plenty for a map, and a smaller payload.
_LINE_DECIMALS = 5
_POINT_DECIMALS = 6


def plan_body(result: PlanResult) -> dict[str, Any]:
    """Everything about the plan except the map link and request metadata."""
    plan = result.plan
    fuel = plan.fuel_plan
    stops = [_stop(stop) for stop in fuel.stops]
    return {
        "start": _location(result.start),
        "finish": _location(result.finish),
        "route": {
            "distance_miles": round(plan.distance_miles, 1),
            "duration_hours": round(plan.duration_seconds / _SECONDS_PER_HOUR, 1),
        },
        "fuel_stops": stops,
        "summary": {
            "total_fuel_cost": str(fuel.total_cost),
            "total_gallons_purchased": str(fuel.total_gallons_purchased),
            "total_gallons_consumed": str(fuel.total_gallons_consumed),
            "starting_fuel_gallons": str(fuel.starting_fuel_gallons),
            "stops": len(stops),
            "assumptions": {
                "max_range_miles": MAX_RANGE_MILES,
                "mpg": MILES_PER_GALLON,
                "starting_fuel": "full_tank",
                "corridor_miles": float(result.corridor_miles),
                "station_location_precision": "city_centroid",
                "detours_to_stations_modelled": False,
                "station_countries": ["US"],
                "stop_cost_for_planning": str(STOP_COST),
            },
        },
        "geojson": _geojson(result, stops),
    }


def route_plan_body(result: PlanResult, map_url: str, computed_in_ms: int) -> dict[str, Any]:
    body = plan_body(result)
    geojson = body.pop("geojson")
    routing = result.routing
    return {
        **body,
        "map": {"url": map_url, "geojson": geojson},
        "meta": {
            "routing_provider": routing.provider,
            "routing_profile": routing.profile,
            "avoid": list(routing.avoid),
            "external_calls": result.external_calls,
            "cache": "hit" if result.cache_hit else "miss",
            "computed_in_ms": computed_in_ms,
        },
    }


def _location(location: ResolvedLocation) -> dict[str, Any]:
    return {
        "query": location.query,
        "label": location.label,
        "lat": round(location.location.lat, _POINT_DECIMALS),
        "lng": round(location.location.lng, _POINT_DECIMALS),
        "resolved_by": location.resolved_by,
    }


def _stop(stop: FuelStop) -> dict[str, Any]:
    station = stop.station
    return {
        "sequence": stop.sequence,
        "station_id": station.id,
        "name": station.name,
        "address": station.address,
        "city": station.city,
        "state": station.state,
        "lat": round(station.location.lat, _POINT_DECIMALS),
        "lng": round(station.location.lng, _POINT_DECIMALS),
        "route_mile": stop.candidate.route_mile,
        "offset_miles": round(stop.candidate.offset_miles, 2),
        "price_per_gallon": format_price(stop.price),
        "gallons": str(stop.gallons),
        "cost": str(stop.cost),
    }


def _geojson(result: PlanResult, stops: list[dict[str, Any]]) -> dict[str, Any]:
    line = result.plan.line.round(_LINE_DECIMALS).tolist()
    features = [
        _feature(
            {"type": "LineString", "coordinates": line},
            {"kind": "route", "distance_miles": round(result.plan.distance_miles, 1)},
        ),
        _point(result.start, "start"),
        _point(result.finish, "finish"),
    ]
    features += [
        _feature(
            {"type": "Point", "coordinates": [stop["lng"], stop["lat"]]},
            {
                "kind": "fuel_stop",
                "sequence": stop["sequence"],
                "station_id": stop["station_id"],
                "name": stop["name"],
                "city": stop["city"],
                "state": stop["state"],
                "route_mile": stop["route_mile"],
                "price_per_gallon": stop["price_per_gallon"],
                "gallons": stop["gallons"],
                "cost": stop["cost"],
            },
        )
        for stop in stops
    ]
    return {"type": "FeatureCollection", "features": features}


def _point(location: ResolvedLocation, kind: str) -> dict[str, Any]:
    point = _location(location)
    return _feature(
        {"type": "Point", "coordinates": [point["lng"], point["lat"]]},
        {"kind": kind, "label": location.label},
    )


def _feature(geometry: dict[str, Any], properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "Feature", "geometry": geometry, "properties": properties}
