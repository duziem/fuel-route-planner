"""Plan and geocode caches over a Django cache alias.

Values are JSON text encoded here, so local memory and Redis store the same thing and nothing
is unpickled from a shared store. Both caches are best effort: an unreadable entry or a failing
backend counts as a miss, so a cache outage costs external calls, never failed requests.
"""

import hashlib
import json
import logging
from decimal import Decimal
from typing import Any

import numpy as np
import redis.exceptions
from django.core.cache import BaseCache
from django_redis.exceptions import ConnectionInterrupted

from planner.application.ports import CacheableFailure, ComputedPlan, PlanKey
from planner.domain.errors import (
    LocationNotFoundError,
    LocationNotRoutableError,
    NoFeasiblePlanError,
    RouteNotFoundError,
    RouteTooLongError,
    SameLocationError,
)
from planner.domain.models import Candidate, Coordinate, FuelPlan, FuelStop, Place, Station

logger = logging.getLogger(__name__)

PLAN_TTL_SECONDS = 24 * 3600
FAILURE_TTL_SECONDS = 3600
GEOCODE_HIT_TTL_SECONDS = 30 * 24 * 3600
GEOCODE_MISS_TTL_SECONDS = 3600

# Raised by django-redis when Redis is unreachable or slow; local memory raises none of these.
CACHE_BACKEND_ERRORS = (redis.exceptions.RedisError, ConnectionInterrupted, OSError)

# Bump when the stored layout changes, so old entries are misses rather than misread.
_SCHEMA = 1
_DECODE_ERRORS = (KeyError, TypeError, ValueError, ArithmeticError, AttributeError)


def _hashed(prefix: str, fields: list[Any]) -> str:
    # Hashing a JSON list keeps the key short, free of separators that could collide and of
    # characters some backends refuse.
    canonical = json.dumps(fields, separators=(",", ":"), ensure_ascii=True)
    return f"{prefix}:v{_SCHEMA}:{hashlib.sha256(canonical.encode()).hexdigest()}"


def plan_cache_key(key: PlanKey) -> str:
    routing = key.routing
    return _hashed(
        "plan",
        [
            routing.provider,
            routing.profile,
            list(routing.avoid),
            routing.snap_radius_metres,
            f"{key.start.lat:.4f},{key.start.lng:.4f}",
            f"{key.finish.lat:.4f},{key.finish.lng:.4f}",
            key.dataset_checksum,
            key.settings_fingerprint,
        ],
    )


def geocode_cache_key(namespace: str, text: str, state: str | None) -> str:
    normalised = " ".join(text.split()).casefold()
    return _hashed("geocode", [namespace, normalised, state.upper() if state else None])


class DjangoPlanCache:
    def __init__(self, cache: BaseCache) -> None:
        self._cache = cache

    def get(self, key: PlanKey) -> ComputedPlan | None:
        entry = _read(self._cache, plan_cache_key(key))
        if entry is None:
            return None
        try:
            if "error" in entry:
                failure = _decode_failure(entry["error"])
            else:
                return _decode_plan(entry["plan"])
        except _DECODE_ERRORS:
            logger.warning("event=cache_entry_unreadable cache=plan")
            return None
        raise failure

    def store(self, key: PlanKey, plan: ComputedPlan) -> None:
        _write(self._cache, plan_cache_key(key), {"plan": _encode_plan(plan)}, PLAN_TTL_SECONDS)

    def store_failure(self, key: PlanKey, failure: CacheableFailure) -> None:
        entry = {"error": _encode_failure(failure)}
        _write(self._cache, plan_cache_key(key), entry, FAILURE_TTL_SECONDS)


class DjangoGeocodeCache:
    """`namespace` names the geocoder and every setting that filters its results, so a
    changed setting never serves results filtered by the old one."""

    def __init__(self, cache: BaseCache, namespace: str) -> None:
        self._cache = cache
        self._namespace = namespace

    def get(self, text: str, state: str | None) -> Place | None:
        entry = _read(self._cache, geocode_cache_key(self._namespace, text, state))
        if entry is None:
            return None
        if entry.get("miss") is True:
            raise LocationNotFoundError
        try:
            place = entry["place"]
            return Place(
                str(place["name"]),
                str(place["state"]),
                Coordinate(float(place["lat"]), float(place["lng"])),
            )
        except _DECODE_ERRORS:
            logger.warning("event=cache_entry_unreadable cache=geocode")
            return None

    def store(self, text: str, state: str | None, place: Place) -> None:
        encoded = {
            "name": place.name,
            "state": place.state,
            "lat": place.location.lat,
            "lng": place.location.lng,
        }
        key = geocode_cache_key(self._namespace, text, state)
        _write(self._cache, key, {"place": encoded}, GEOCODE_HIT_TTL_SECONDS)

    def store_miss(self, text: str, state: str | None) -> None:
        key = geocode_cache_key(self._namespace, text, state)
        _write(self._cache, key, {"miss": True}, GEOCODE_MISS_TTL_SECONDS)


def _read(cache: BaseCache, key: str) -> dict[str, Any] | None:
    try:
        stored = cache.get(key)
    except CACHE_BACKEND_ERRORS as error:
        logger.warning("event=cache_unavailable operation=get error=%r", type(error).__name__)
        return None
    if stored is None:
        return None
    try:
        entry = json.loads(stored)
        if not isinstance(entry, dict) or entry.get("v") != _SCHEMA:
            raise ValueError
    except (*_DECODE_ERRORS, RecursionError):
        logger.warning("event=cache_entry_unreadable key=%s", key)
        return None
    return entry


def _write(cache: BaseCache, key: str, entry: dict[str, Any], timeout: int) -> None:
    text = json.dumps({"v": _SCHEMA, **entry}, separators=(",", ":"))
    try:
        cache.set(key, text, timeout=timeout)
    except CACHE_BACKEND_ERRORS as error:
        logger.warning("event=cache_unavailable operation=set error=%r", type(error).__name__)


def _encode_plan(plan: ComputedPlan) -> dict[str, Any]:
    fuel = plan.fuel_plan
    return {
        "line": plan.line.tolist(),
        "distance_miles": plan.distance_miles,
        "duration_seconds": plan.duration_seconds,
        "stops": [_encode_stop(stop) for stop in fuel.stops],
        "total_cost": str(fuel.total_cost),
        "total_gallons_purchased": str(fuel.total_gallons_purchased),
        "total_gallons_consumed": str(fuel.total_gallons_consumed),
        "starting_fuel_gallons": str(fuel.starting_fuel_gallons),
    }


def _encode_stop(stop: FuelStop) -> dict[str, Any]:
    station = stop.station
    return {
        "sequence": stop.sequence,
        "position": stop.candidate.position,
        "offset_miles": stop.candidate.offset_miles,
        "gallons": str(stop.gallons),
        "cost": str(stop.cost),
        "station": {
            "id": station.id,
            "name": station.name,
            "address": station.address,
            "city": station.city,
            "state": station.state,
            "lat": station.location.lat,
            "lng": station.location.lng,
            "price": str(station.price),
        },
    }


def _decode_plan(data: dict[str, Any]) -> ComputedPlan:
    line = np.asarray(data["line"], dtype=np.float64)
    if line.ndim != 2 or line.shape[1] != 2:  # noqa: PLR2004 - [lon, lat] rows
        raise ValueError
    line.setflags(write=False)
    return ComputedPlan(
        line=line,
        distance_miles=float(data["distance_miles"]),
        duration_seconds=float(data["duration_seconds"]),
        fuel_plan=FuelPlan(
            stops=tuple(_decode_stop(stop) for stop in data["stops"]),
            total_cost=Decimal(data["total_cost"]),
            total_gallons_purchased=Decimal(data["total_gallons_purchased"]),
            total_gallons_consumed=Decimal(data["total_gallons_consumed"]),
            starting_fuel_gallons=Decimal(data["starting_fuel_gallons"]),
        ),
    )


def _decode_stop(data: dict[str, Any]) -> FuelStop:
    station = data["station"]
    return FuelStop(
        sequence=int(data["sequence"]),
        candidate=Candidate(
            station=Station(
                id=int(station["id"]),
                name=str(station["name"]),
                address=str(station["address"]),
                city=str(station["city"]),
                state=str(station["state"]),
                location=Coordinate(float(station["lat"]), float(station["lng"])),
                price=Decimal(station["price"]),
            ),
            position=int(data["position"]),
            offset_miles=float(data["offset_miles"]),
        ),
        gallons=Decimal(data["gallons"]),
        cost=Decimal(data["cost"]),
    )


_FAILURE_CODES: dict[type[CacheableFailure], str] = {
    RouteNotFoundError: "route_not_found",
    RouteTooLongError: "route_too_long",
    SameLocationError: "same_location",
    LocationNotRoutableError: "location_not_routable",
    NoFeasiblePlanError: "no_feasible_fuel_plan",
}


def _encode_failure(failure: CacheableFailure) -> dict[str, Any]:
    details: dict[str, Any] = {}
    if isinstance(failure, LocationNotRoutableError):
        details = {"end": failure.end}
    elif isinstance(failure, NoFeasiblePlanError):
        details = {"gap_start": failure.gap_start, "gap_end": failure.gap_end}
    return {"code": _FAILURE_CODES[type(failure)], "details": details}


def _decode_failure(data: dict[str, Any]) -> CacheableFailure:
    details = data["details"]
    match data["code"]:
        case "route_not_found":
            return RouteNotFoundError()
        case "route_too_long":
            return RouteTooLongError()
        case "same_location":
            return SameLocationError()
        case "location_not_routable" if details["end"] in {"start", "finish", None}:
            return LocationNotRoutableError(details["end"])
        case "no_feasible_fuel_plan":
            return NoFeasiblePlanError(int(details["gap_start"]), int(details["gap_end"]))
    raise ValueError
