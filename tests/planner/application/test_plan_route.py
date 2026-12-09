from dataclasses import dataclass, field
from decimal import Decimal

import pytest

from planner.application import plan_route
from planner.application.deadline import Deadline
from planner.application.errors import (
    ServiceNotReadyError,
    UpstreamError,
    UpstreamUnavailableError,
)
from planner.application.locations import LocationResolver
from planner.application.plan_route import PlanRoute, PlanSettings, PlanTrace
from planner.application.ports import PlanKey, StationDataset
from planner.domain.errors import (
    NoFeasiblePlanError,
    OutOfRangeError,
    RouteNotFoundError,
    SameLocationError,
)
from planner.domain.models import Coordinate, Place
from tests.planner.domain.factories import make_station

from .fakes import (
    CHICAGO,
    PROFILE,
    TEST_USA,
    CountingBudget,
    FakeGeocoder,
    FakePlaces,
    FakeRoutingProvider,
    FixedStations,
    MemoryGeocodeCache,
    MemoryPlanCache,
)

# A straight road along latitude 40 from Kansas to Indiana: ~656 miles.
WEST = Place("Westville", "KS", Coordinate(40.0, -100.0))
EAST = Place("Eastville", "IN", Coordinate(40.0, -87.6))
NEAR_WEST = Place("Westville Junction", "KS", Coordinate(40.0005, -100.0005))
ROAD = [[-100.0 + 0.01 * step, 40.0] for step in range(1241)]
# Every ~105 miles along the road, the cheapest in the middle.
STATIONS = [
    make_station(1, "4.000", lat=40.0, lng=-98.0),
    make_station(2, "3.000", lat=40.0, lng=-96.0),
    make_station(3, "5.000", lat=40.0, lng=-94.0),
    make_station(4, "3.500", lat=40.0, lng=-92.0),
]


@dataclass
class Setup:
    provider: FakeRoutingProvider = field(default_factory=lambda: FakeRoutingProvider(ROAD))
    stations: FixedStations = field(default_factory=lambda: FixedStations(STATIONS))
    geocoder: FakeGeocoder | None = None
    budget: CountingBudget = field(default_factory=CountingBudget)
    settings: PlanSettings = field(default_factory=lambda: PlanSettings(corridor_miles=5))
    cache: MemoryPlanCache = field(default_factory=MemoryPlanCache)

    def __post_init__(self) -> None:
        resolver = LocationResolver(
            FakePlaces(WEST, EAST, NEAR_WEST, CHICAGO),
            TEST_USA,
            self.geocoder,
            MemoryGeocodeCache(),
            CountingBudget(),
        )
        self.use_case = PlanRoute(
            resolver=resolver,
            stations=self.stations,
            provider=self.provider,
            plan_cache=self.cache,
            directions_budget=self.budget,
            settings=self.settings,
        )

    def run(self, start: str = "Westville, KS", finish: str = "Eastville, IN") -> PlanTrace:
        trace = PlanTrace()
        self.result = self.use_case.execute(start, finish, trace)
        return trace


def test_an_uncached_plan_costs_one_routing_call() -> None:
    setup = Setup()
    trace = setup.run()
    result = setup.result
    assert trace.logical_calls == 1
    assert trace.cache == "miss"
    assert not result.cache_hit
    assert result.external_calls == 1
    assert setup.budget.used == 1
    assert result.routing == PROFILE
    assert result.start.label == "Westville, KS"
    assert result.finish.label == "Eastville, IN"
    assert trace.start == result.start
    assert trace.finish == result.finish


def test_the_plan_buys_the_cheapest_fuel_and_reconciles() -> None:
    setup = Setup()
    setup.run()
    plan = setup.result.plan
    fuel = plan.fuel_plan
    # 656 miles from a full tank: one purchase of ~156 miles of range, at the $3.00 station.
    assert [stop.station.id for stop in fuel.stops] == [2]
    assert fuel.total_cost == sum(stop.cost for stop in fuel.stops)
    assert fuel.total_gallons_purchased + fuel.starting_fuel_gallons == fuel.total_gallons_consumed
    assert fuel.total_cost == (fuel.stops[0].gallons * Decimal("3.000")).quantize(Decimal("0.01"))
    assert plan.distance_miles == pytest.approx(656.32, abs=0.01)
    assert plan.duration_seconds == 3600.0
    assert len(plan.line) == 2  # a straight road simplifies to its ends


def test_the_provider_is_called_with_the_rounded_ends() -> None:
    setup = Setup()
    setup.run("40.000049,-100.000049", "Eastville, IN")
    assert setup.provider.calls == [(Coordinate(40.0, -100.0), EAST.location)]


def test_a_cached_plan_needs_no_external_call() -> None:
    setup = Setup()
    setup.run()
    trace = setup.run()
    assert trace.logical_calls == 0
    assert trace.cache == "hit"
    assert setup.result.cache_hit
    assert setup.result.external_calls == 0
    assert len(setup.provider.calls) == 1
    assert setup.budget.used == 1


def test_the_key_holds_the_dataset_and_settings() -> None:
    setup = Setup()
    setup.run()
    (key,) = setup.cache.plans
    assert isinstance(key, PlanKey)
    assert key.dataset_checksum == "stations-v1"
    assert key.settings_fingerprint == PlanSettings(corridor_miles=5).fingerprint
    assert key.routing == PROFILE


def test_new_station_data_or_settings_are_a_cache_miss() -> None:
    cache = MemoryPlanCache()
    Setup(cache=cache).run()
    other_data = Setup(cache=cache, stations=FixedStations(STATIONS, checksum="stations-v2"))
    assert other_data.run().cache == "miss"
    other_settings = Setup(cache=cache, settings=PlanSettings(corridor_miles=2))
    assert other_settings.run().cache == "miss"
    assert len(cache.plans) == 3


def test_the_settings_fingerprint_covers_every_setting() -> None:
    base = PlanSettings(corridor_miles=5)
    variants = [
        PlanSettings(corridor_miles=6),
        PlanSettings(corridor_miles=5, step_miles=0.25),
        PlanSettings(corridor_miles=5, simplify_tolerance_degrees=0.001),
    ]
    fingerprints = {base.fingerprint, *(variant.fingerprint for variant in variants)}
    assert len(fingerprints) == 4
    assert base.fingerprint == PlanSettings(corridor_miles=5.0).fingerprint


def test_the_settings_fingerprint_covers_the_stop_cost(monkeypatch: pytest.MonkeyPatch) -> None:
    before = PlanSettings(corridor_miles=5).fingerprint
    monkeypatch.setattr(plan_route, "STOP_COST", Decimal("25.00"))
    assert PlanSettings(corridor_miles=5).fingerprint != before


@pytest.mark.parametrize(
    "settings",
    [
        {"corridor_miles": 0.4},
        {"corridor_miles": 10.5},
        {"corridor_miles": 5, "step_miles": 0},
        {"corridor_miles": 5, "simplify_tolerance_degrees": -1},
    ],
)
def test_settings_are_validated(settings: dict[str, float]) -> None:
    with pytest.raises(OutOfRangeError):
        PlanSettings(**settings)


def test_an_exhausted_budget_refuses_without_calling_or_caching() -> None:
    setup = Setup(budget=CountingBudget(limit=0, retry_after=12))
    with pytest.raises(UpstreamUnavailableError) as caught:
        setup.run()
    assert caught.value.retry_after == 12
    assert setup.provider.calls == []
    assert setup.cache.plans == {}


def test_outcomes_fixed_by_the_key_are_cached() -> None:
    setup = Setup(FakeRoutingProvider(fail=RouteNotFoundError()))
    for _ in range(2):
        with pytest.raises(RouteNotFoundError):
            setup.run()
    assert len(setup.provider.calls) == 1


def test_an_infeasible_plan_is_cached_with_its_gap() -> None:
    setup = Setup(stations=FixedStations([make_station(9, lat=0.0, lng=0.0)]))
    for _ in range(2):
        with pytest.raises(NoFeasiblePlanError) as caught:
            setup.run()
        assert caught.value.gap_start == 0
    assert len(setup.provider.calls) == 1


def test_upstream_failures_are_not_cached() -> None:
    setup = Setup(FakeRoutingProvider(fail=UpstreamError("fake")))
    for _ in range(2):
        with pytest.raises(UpstreamError):
            setup.run()
    assert len(setup.provider.calls) == 2
    assert setup.cache.plans == {}


@pytest.mark.parametrize("finish", ["Westville, KS", "Westville Junction, KS", "40.0,-100.0"])
def test_ends_less_than_a_tenth_of_a_mile_apart_are_the_same_location(finish: str) -> None:
    setup = Setup()
    with pytest.raises(SameLocationError) as caught:
        setup.run("Westville, KS", finish)
    assert "0.1 mi" in str(caught.value)
    assert setup.provider.calls == []
    assert setup.budget.used == 0


def test_ends_a_little_further_apart_are_routed() -> None:
    setup = Setup()
    setup.run("40.0,-100.0", "40.0,-99.997")  # ~0.16 mi
    assert len(setup.provider.calls) == 1


class NotReady:
    def get(self) -> StationDataset:
        raise ServiceNotReadyError


def test_missing_station_data_fails_before_any_external_call() -> None:
    geocoder = FakeGeocoder({"Somewhere": WEST})
    setup = Setup(geocoder=geocoder)
    setup.use_case = PlanRoute(
        resolver=LocationResolver(
            FakePlaces(), TEST_USA, geocoder, MemoryGeocodeCache(), CountingBudget()
        ),
        stations=NotReady(),
        provider=setup.provider,
        plan_cache=setup.cache,
        directions_budget=setup.budget,
        settings=PlanSettings(corridor_miles=5),
    )
    with pytest.raises(ServiceNotReadyError):
        setup.run("Somewhere", "Eastville, IN")
    assert geocoder.calls == []
    assert setup.provider.calls == []


def test_two_geocodes_and_a_route_are_three_calls_under_one_deadline() -> None:
    deadlines: list[Deadline] = []
    geocoder = FakeGeocoder({"Kansas farm": WEST, "Indiana farm": EAST})
    setup = Setup(FakeRoutingProvider(ROAD, on_call=deadlines.append), geocoder=geocoder)
    trace = setup.run("Kansas farm", "Indiana farm")
    assert trace.logical_calls == 3
    assert setup.result.external_calls == 3
    assert setup.result.start.resolved_by == "geocoder"
    assert len({id(deadline) for deadline in [*geocoder.deadlines, *deadlines]}) == 1


def test_the_trace_keeps_what_happened_when_a_request_fails() -> None:
    setup = Setup(FakeRoutingProvider(fail=UpstreamError("fake")))
    trace = PlanTrace()
    with pytest.raises(UpstreamError):
        setup.use_case.execute("Westville, KS", "Eastville, IN", trace)
    assert trace.logical_calls == 1
    assert trace.cache == "miss"
    assert trace.start is not None
    assert trace.start.label == "Westville, KS"


def test_a_cached_failure_counts_as_a_cache_hit() -> None:
    setup = Setup(FakeRoutingProvider(fail=RouteNotFoundError()))
    first, second = PlanTrace(), PlanTrace()
    for trace in (first, second):
        with pytest.raises(RouteNotFoundError):
            setup.use_case.execute("Westville, KS", "Eastville, IN", trace)
    assert (first.cache, second.cache) == ("miss", "hit")
    assert second.logical_calls == 0
