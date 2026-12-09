import dataclasses
import logging
from collections.abc import Iterator
from decimal import Decimal
from typing import Any
from unittest import mock

import numpy as np
import pytest
import redis.exceptions
from django.core.cache import BaseCache, caches

from planner.application.ports import ComputedPlan, PlanKey, RoutingProfile
from planner.domain.errors import (
    LocationNotFoundError,
    LocationNotRoutableError,
    NoFeasiblePlanError,
    RouteNotFoundError,
    RouteTooLongError,
    SameLocationError,
)
from planner.domain.models import Coordinate, FuelPlan, FuelStop, Place
from planner.infrastructure.cache import (
    FAILURE_TTL_SECONDS,
    GEOCODE_HIT_TTL_SECONDS,
    GEOCODE_MISS_TTL_SECONDS,
    PLAN_TTL_SECONDS,
    DjangoGeocodeCache,
    DjangoPlanCache,
    geocode_cache_key,
    plan_cache_key,
)
from tests.planner.domain.factories import make_candidate

ORS = RoutingProfile("openrouteservice", "driving-hgv", ("ferries",), 5000)
KEY = PlanKey(ORS, Coordinate(41.8781, -87.6298), Coordinate(34.0522, -118.2437), "abc", "def")


@pytest.fixture(autouse=True)
def empty_caches() -> Iterator[None]:
    caches["default"].clear()
    caches["counters"].clear()
    yield
    caches["default"].clear()
    caches["counters"].clear()


def computed_plan() -> ComputedPlan:
    stops = (
        FuelStop(1, make_candidate(11, 51_234, "3.12345678"), Decimal("12.345"), Decimal("38.56")),
        FuelStop(2, make_candidate(12, 98_000, "2.999"), Decimal("40.000"), Decimal("119.96")),
    )
    line = np.array([[-87.6298, 41.8781], [-100.123456789, 39.5], [-118.2437, 34.0522]])
    return ComputedPlan(
        line=line,
        distance_miles=2015.4321,
        duration_seconds=108_000.5,
        fuel_plan=FuelPlan(
            stops=stops,
            total_cost=Decimal("158.52"),
            total_gallons_purchased=Decimal("52.345"),
            total_gallons_consumed=Decimal("201.543"),
            starting_fuel_gallons=Decimal("50.000"),
        ),
    )


def assert_same_plan(actual: ComputedPlan | None, expected: ComputedPlan) -> None:
    assert actual is not None
    assert np.array_equal(actual.line, expected.line)
    assert not actual.line.flags.writeable
    assert actual.distance_miles == expected.distance_miles
    assert actual.duration_seconds == expected.duration_seconds
    assert actual.fuel_plan == expected.fuel_plan


# Plan keys


def test_equal_plan_keys_give_equal_cache_keys() -> None:
    same = PlanKey(ORS, Coordinate(41.87812, -87.62981), KEY.finish, "abc", "def")
    assert plan_cache_key(same) == plan_cache_key(KEY)


@pytest.mark.parametrize(
    "changed",
    [
        dataclasses.replace(KEY, routing=dataclasses.replace(ORS, provider="osrm")),
        dataclasses.replace(KEY, routing=dataclasses.replace(ORS, profile="driving-car")),
        dataclasses.replace(KEY, routing=dataclasses.replace(ORS, avoid=())),
        dataclasses.replace(KEY, routing=dataclasses.replace(ORS, avoid=("ferr", "ies"))),
        dataclasses.replace(KEY, routing=dataclasses.replace(ORS, snap_radius_metres=4000)),
        dataclasses.replace(KEY, start=Coordinate(41.8782, -87.6298)),
        dataclasses.replace(KEY, start=Coordinate(41.8781, -87.6299)),
        dataclasses.replace(KEY, finish=Coordinate(34.0523, -118.2437)),
        dataclasses.replace(KEY, start=KEY.finish, finish=KEY.start),
        dataclasses.replace(KEY, dataset_checksum="abd"),
        dataclasses.replace(KEY, settings_fingerprint="deg"),
        dataclasses.replace(KEY, dataset_checksum="abc:def", settings_fingerprint=""),
    ],
)
def test_any_change_to_the_plan_key_changes_the_cache_key(changed: PlanKey) -> None:
    assert plan_cache_key(changed) != plan_cache_key(KEY)


def test_cache_keys_are_short_and_safe_for_every_backend() -> None:
    key = plan_cache_key(KEY)
    assert key.isascii()
    assert " " not in key
    assert len(key) < 100


# Plans


def test_a_plan_round_trips_through_json() -> None:
    cache = DjangoPlanCache(caches["default"])
    assert cache.get(KEY) is None
    plan = computed_plan()
    cache.store(KEY, plan)
    assert isinstance(caches["default"].get(plan_cache_key(KEY)), str)
    assert_same_plan(cache.get(KEY), plan)


def test_a_plan_without_stops_round_trips() -> None:
    plan = dataclasses.replace(
        computed_plan(),
        fuel_plan=FuelPlan(
            (), Decimal("0.00"), Decimal("0.000"), Decimal("20.000"), Decimal("50.000")
        ),
    )
    cache = DjangoPlanCache(caches["default"])
    cache.store(KEY, plan)
    assert_same_plan(cache.get(KEY), plan)


@pytest.mark.parametrize(
    ("failure", "details"),
    [
        (RouteNotFoundError(), {}),
        (RouteTooLongError(), {}),
        (SameLocationError(), {}),
        (LocationNotRoutableError("finish"), {"end": "finish"}),
        (LocationNotRoutableError(None), {"end": None}),
        (NoFeasiblePlanError(51_000, 112_345), {"gap_start": 51_000, "gap_end": 112_345}),
    ],
)
def test_cached_failures_are_raised_again(failure: Exception, details: dict[str, Any]) -> None:
    cache = DjangoPlanCache(caches["default"])
    cache.store_failure(KEY, failure)  # type: ignore[arg-type]
    with pytest.raises(type(failure)) as raised:
        cache.get(KEY)
    assert str(raised.value) == str(failure)
    for name, value in details.items():
        assert getattr(raised.value, name) == value


def test_plans_and_failures_expire_on_their_own_schedules() -> None:
    backend = caches["default"]
    cache = DjangoPlanCache(backend)
    with mock.patch.object(backend, "set", wraps=backend.set) as spy:
        cache.store(KEY, computed_plan())
        cache.store_failure(KEY, RouteNotFoundError())
    assert [call.kwargs["timeout"] for call in spy.call_args_list] == [
        PLAN_TTL_SECONDS,
        FAILURE_TTL_SECONDS,
    ]
    assert PLAN_TTL_SECONDS == 24 * 3600
    assert FAILURE_TTL_SECONDS == 3600


@pytest.mark.parametrize(
    "stored",
    [
        "not json",
        "[]",
        '{"v": 99, "error": {"code": "route_not_found", "details": {}}}',
        '{"v": 1}',
        '{"v": 1, "error": {"code": "unknown_code", "details": {}}}',
        '{"v": 1, "error": {"code": "no_feasible_fuel_plan", "details": {}}}',
        '{"v": 1, "plan": {"line": [[1, 2]]}}',
        '{"v": 1, "plan": {"line": [1, 2]}}',
        12345,
    ],
)
def test_unreadable_entries_are_misses(stored: object, caplog: pytest.LogCaptureFixture) -> None:
    caches["default"].set(plan_cache_key(KEY), stored)
    assert DjangoPlanCache(caches["default"]).get(KEY) is None
    assert "event=cache_entry_unreadable" in caplog.text


class BrokenCache(BaseCache):
    def __init__(self) -> None:
        super().__init__({})

    def get(self, *args: Any, **kwargs: Any) -> Any:
        raise redis.exceptions.ConnectionError("down")

    def set(self, *args: Any, **kwargs: Any) -> None:
        raise redis.exceptions.TimeoutError("slow")


def test_plan_cache_is_best_effort_when_the_backend_fails(caplog: pytest.LogCaptureFixture) -> None:
    cache = DjangoPlanCache(BrokenCache())
    assert cache.get(KEY) is None
    cache.store(KEY, computed_plan())
    cache.store_failure(KEY, RouteNotFoundError())
    assert caplog.text.count("event=cache_unavailable") == 3


def test_culling_the_plan_cache_leaves_counters_alone() -> None:
    caches["counters"].set("budget:directions:day:1", 1234, 3600)
    for index in range(1500):
        caches["default"].set(f"plan:{index}", "x", 3600)
    assert caches["counters"].get("budget:directions:day:1") == 1234


# Geocodes

PLACE = Place("233 South Wacker Drive, Chicago, IL, USA", "IL", Coordinate(41.878658, -87.635868))


def test_geocode_hits_and_misses_are_remembered() -> None:
    cache = DjangoGeocodeCache(caches["default"], "pelias:0.6")
    assert cache.get("233 S Wacker Dr", "IL") is None
    cache.store("233 S Wacker Dr", "IL", PLACE)
    assert cache.get("233 S Wacker Dr", "IL") == PLACE
    cache.store_miss("qwxzvbn", None)
    with pytest.raises(LocationNotFoundError):
        cache.get("qwxzvbn", None)


def test_geocode_keys_ignore_case_and_spacing_but_not_the_state() -> None:
    cache = DjangoGeocodeCache(caches["default"], "pelias:0.6")
    cache.store("233 S Wacker Dr", "IL", PLACE)
    assert cache.get("  233 s  WACKER dr ", "il") == PLACE
    assert cache.get("233 S Wacker Dr", None) is None
    assert cache.get("233 S Wacker Dr", "IN") is None


def test_geocode_keys_depend_on_the_namespace() -> None:
    DjangoGeocodeCache(caches["default"], "pelias:0.6").store("Chicago", None, PLACE)
    assert DjangoGeocodeCache(caches["default"], "pelias:0.8").get("Chicago", None) is None


@pytest.mark.parametrize("text", ["São Paulo Ave, Miami, FL", "x" * 500, "a\tb", "a:b"])
def test_any_text_makes_a_valid_key(text: str) -> None:
    cache = DjangoGeocodeCache(caches["default"], "pelias:0.6")
    cache.store(text, None, PLACE)
    assert cache.get(text, None) == PLACE


def test_geocode_hits_and_misses_expire_on_their_own_schedules() -> None:
    backend = caches["default"]
    cache = DjangoGeocodeCache(backend, "pelias:0.6")
    with mock.patch.object(backend, "set", wraps=backend.set) as spy:
        cache.store("Chicago", None, PLACE)
        cache.store_miss("nowhere", None)
    assert [call.kwargs["timeout"] for call in spy.call_args_list] == [
        GEOCODE_HIT_TTL_SECONDS,
        GEOCODE_MISS_TTL_SECONDS,
    ]
    assert GEOCODE_HIT_TTL_SECONDS == 30 * 24 * 3600
    assert GEOCODE_MISS_TTL_SECONDS == 3600


@pytest.mark.parametrize(
    "stored",
    [
        "{",
        '{"v": 1}',
        '{"v": 1, "place": {"name": "x"}}',
        '{"v": 1, "place": {"name": "x", "state": "IL", "lat": 99, "lng": 0}}',
    ],
)
def test_unreadable_geocode_entries_are_misses(stored: str) -> None:
    caches["default"].set(geocode_cache_key("pelias:0.6", "Chicago", None), stored)
    assert DjangoGeocodeCache(caches["default"], "pelias:0.6").get("Chicago", None) is None


def test_geocode_cache_is_best_effort_when_the_backend_fails() -> None:
    cache = DjangoGeocodeCache(BrokenCache(), "pelias:0.6")
    assert cache.get("Chicago", None) is None
    cache.store("Chicago", None, PLACE)
    cache.store_miss("nowhere", None)


def test_logs_never_include_cached_text(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    DjangoGeocodeCache(BrokenCache(), "pelias:0.6").get("1600 Secret Lane", None)
    assert "Secret" not in caplog.text
