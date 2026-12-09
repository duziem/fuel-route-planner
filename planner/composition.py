"""Composition root: the only module that wires infrastructure adapters into the use cases."""

from functools import cache
from typing import cast

import requests
from django.conf import settings
from django.core.cache import BaseCache, caches
from django.utils.connection import ConnectionProxy

from planner.application.locations import LocationResolver
from planner.application.plan_route import PlanRoute, PlanSettings
from planner.application.ports import (
    GeocodeCache,
    Geocoder,
    PlanCache,
    RoutingProvider,
    StationIndexSource,
    UpstreamBudget,
)
from planner.domain.boundary import Boundary
from planner.infrastructure.budget import CacheUpstreamBudget
from planner.infrastructure.cache import CACHE_BACKEND_ERRORS, DjangoGeocodeCache, DjangoPlanCache
from planner.infrastructure.geocoding import pelias
from planner.infrastructure.places import DatabasePlaceLookup
from planner.infrastructure.routing import ors, osrm
from planner.infrastructure.station_index import DatabaseStationIndexSource
from planner.infrastructure.upstream import RequestsTransport, UpstreamClient, counting_attempts
from planner.infrastructure.usa_boundary import load_boundary

# The OSRM demo server's usage policy asks every client to identify itself.
_USER_AGENT = "fuel-route-planner/1.0"

# For the API layer, which may not import infrastructure directly: errors a failing cache
# backend raises, and the per-request count of HTTP attempts for the request log.
cache_backend_errors = CACHE_BACKEND_ERRORS
counting_http_attempts = counting_attempts


@cache
def station_index_source() -> StationIndexSource:
    """The process-wide station index source; it builds the index once."""
    return DatabaseStationIndexSource()


@cache
def _transport() -> RequestsTransport:
    session = requests.Session()
    session.headers["User-Agent"] = _USER_AGENT
    return RequestsTransport(session)


def build_routing_provider(name: str) -> RoutingProvider:
    """A provider by name ("ors" or "osrm"), configured from settings."""
    radius = settings.ROUTING_SNAP_RADIUS_METRES
    if name == "osrm":
        client = UpstreamClient(osrm.SERVICE, _transport())
        return osrm.OsrmRoutingProvider(client, settings.OSRM_BASE_URL, radius)
    client = UpstreamClient(ors.SERVICE, _transport())
    return ors.OrsRoutingProvider(client, settings.ORS_BASE_URL, settings.ORS_API_KEY, radius)


@cache
def routing_provider() -> RoutingProvider:
    return build_routing_provider(settings.ROUTING_PROVIDER)


@cache
def geocoder() -> Geocoder | None:
    """The fallback geocoder, available whenever an ORS key is set (whichever router is used)."""
    if not settings.ORS_API_KEY:
        return None
    client = UpstreamClient(pelias.SERVICE, _transport())
    return pelias.PeliasGeocoder(
        client, settings.ORS_GEOCODE_BASE_URL, settings.ORS_API_KEY, settings.GEOCODE_MIN_CONFIDENCE
    )


def _store(alias: str) -> BaseCache:
    # Django keeps one cache object per thread; the proxy resolves it on every use.
    return cast(BaseCache, ConnectionProxy(caches, alias))


@cache
def plan_cache() -> PlanCache:
    return DjangoPlanCache(_store("default"))


@cache
def geocode_cache() -> GeocodeCache:
    namespace = f"{pelias.SERVICE}:{settings.GEOCODE_MIN_CONFIDENCE}"
    return DjangoGeocodeCache(_store("default"), namespace)


@cache
def directions_budget() -> UpstreamBudget:
    return CacheUpstreamBudget(
        "directions",
        settings.DIRECTIONS_BUDGET_PER_MINUTE,
        settings.DIRECTIONS_BUDGET_PER_DAY,
        _store("counters"),
    )


@cache
def geocode_budget() -> UpstreamBudget:
    return CacheUpstreamBudget(
        "geocoding",
        settings.GEOCODE_BUDGET_PER_MINUTE,
        settings.GEOCODE_BUDGET_PER_DAY,
        _store("counters"),
    )


@cache
def usa_boundary() -> Boundary:
    return load_boundary(settings.DATA_DIR / "us_boundary.geojson")


@cache
def location_resolver() -> LocationResolver:
    return LocationResolver(
        DatabasePlaceLookup(), usa_boundary(), geocoder(), geocode_cache(), geocode_budget()
    )


@cache
def plan_route() -> PlanRoute:
    return PlanRoute(
        resolver=location_resolver(),
        stations=station_index_source(),
        provider=routing_provider(),
        plan_cache=plan_cache(),
        directions_budget=directions_budget(),
        settings=PlanSettings(corridor_miles=settings.CORRIDOR_MILES),
    )
