import itertools
from collections.abc import Sequence
from decimal import Decimal
from fractions import Fraction

import pytest
from hypothesis import event, example, given, settings
from hypothesis import strategies as st

from planner.domain.constants import HUNDREDTHS_PER_GALLON, STOP_COST, TANK_CAPACITY
from planner.domain.errors import NoFeasiblePlanError
from planner.domain.models import Candidate
from planner.domain.money import build_fuel_plan
from planner.domain.optimizer import Purchase, plan_purchases

from .factories import make_candidate
from .oracle import cheapest

FREE = Decimal(0)


def bought(purchases: Sequence[Purchase]) -> list[tuple[int, int]]:
    return [(p.candidate.station.id, p.range_hundredths) for p in purchases]


def fuel_bill(purchases: Sequence[Purchase]) -> Fraction:
    """Exact dollars for the fuel bought."""
    spend = sum(
        (Fraction(p.candidate.station.price) * p.range_hundredths for p in purchases), Fraction(0)
    )
    return spend / HUNDREDTHS_PER_GALLON


def objective(purchases: Sequence[Purchase], stop_cost: Decimal) -> tuple[Fraction, int]:
    return fuel_bill(purchases) + Fraction(stop_cost) * len(purchases), len(purchases)


def best_possible(
    candidates: Sequence[Candidate], length: int, capacity: int, stop_cost: Decimal
) -> tuple[Fraction, int] | None:
    """The oracle's lowest (objective in dollars, stops)."""
    stations = [(c.position, Fraction(c.station.price)) for c in candidates]
    best = cheapest(stations, length, capacity, Fraction(stop_cost) * HUNDREDTHS_PER_GALLON)
    return None if best is None else (best[0] / HUNDREDTHS_PER_GALLON, best[1])


def test_the_default_stop_cost_is_twenty_dollars() -> None:
    assert Decimal("20.00") == STOP_COST


def test_trip_shorter_than_the_range_needs_no_fuel() -> None:
    candidates = [make_candidate(1, 10_000, "2.000")]
    assert plan_purchases(candidates, route_length=49_999) == []


def test_trip_of_exactly_the_range_needs_no_fuel() -> None:
    assert plan_purchases([make_candidate(1, 10_000)], route_length=50_000) == []


def test_zero_length_trip_needs_no_fuel() -> None:
    assert plan_purchases([make_candidate(1, 0)], route_length=0) == []
    assert plan_purchases([], route_length=0) == []


def test_one_hundredth_past_the_range_buys_a_tiny_top_up() -> None:
    purchases = plan_purchases([make_candidate(1, 10_000)], route_length=50_001)
    assert bought(purchases) == [(1, 1)]


def test_trip_with_no_stations_and_longer_than_the_range_is_infeasible() -> None:
    with pytest.raises(NoFeasiblePlanError) as raised:
        plan_purchases([], route_length=50_001)
    assert (raised.value.gap_start, raised.value.gap_end) == (0, 50_001)


def test_gap_longer_than_the_range_reports_where_it_is() -> None:
    candidates = [make_candidate(1, 40_000), make_candidate(2, 95_000)]
    with pytest.raises(NoFeasiblePlanError) as raised:
        plan_purchases(candidates, route_length=120_000)
    error = raised.value
    assert (error.gap_start, error.gap_end) == (40_000, 95_000)
    assert (error.gap_start_miles, error.gap_end_miles) == (400.0, 950.0)
    assert "mile 400.00" in str(error)
    assert "mile 950.00" in str(error)


def test_the_first_of_several_gaps_is_reported() -> None:
    candidates = [make_candidate(1, 60_000), make_candidate(2, 120_000)]
    with pytest.raises(NoFeasiblePlanError) as raised:
        plan_purchases(candidates, route_length=180_000)
    assert (raised.value.gap_start, raised.value.gap_end) == (0, 60_000)


def test_final_gap_to_the_destination_is_reported() -> None:
    with pytest.raises(NoFeasiblePlanError) as raised:
        plan_purchases([make_candidate(1, 30_000)], route_length=90_000)
    assert (raised.value.gap_start, raised.value.gap_end) == (30_000, 90_000)


# A 900-mile trip with station A at mile 495 ($3.60) and station B at mile 505, at $10 a stop.
def _a_then_b(price_of_b: str) -> list[Candidate]:
    return [make_candidate(1, 49_500, "3.600"), make_candidate(2, 50_500, price_of_b)]


def test_one_stop_wins_when_a_second_saves_less_than_it_costs() -> None:
    purchases = plan_purchases(_a_then_b("3.590"), 90_000, stop_cost=Decimal(10))
    # One stop: 40 gal at A = $144.00 (+ $10). Two stops: 0.5 gal at A ($1.80) + 39.5 gal at
    # B ($141.805) = $143.61 of fuel, but $20 of stops.
    assert bought(purchases) == [(1, 40_000)]
    assert fuel_bill(purchases) == Decimal("144.00")


def test_a_big_price_drop_is_worth_a_second_stop() -> None:
    purchases = plan_purchases(_a_then_b("3.200"), 90_000, stop_cost=Decimal(10))
    # $1.80 at A + 39.5 gal x $3.20 = $126.40 at B: $128.20 + $20 of stops < $144.00 + $10.
    assert bought(purchases) == [(1, 500), (2, 39_500)]
    assert fuel_bill(purchases) == Decimal("128.20")


def test_free_stops_split_fuel_for_any_saving() -> None:
    purchases = plan_purchases(_a_then_b("3.590"), 90_000, stop_cost=FREE)
    assert bought(purchases) == [(1, 500), (2, 39_500)]


def test_the_reported_fuel_cost_excludes_the_stop_cost() -> None:
    purchases = plan_purchases(_a_then_b("3.590"), 90_000, stop_cost=Decimal(10))
    plan = build_fuel_plan(purchases, 90_000)
    assert plan.total_cost == Decimal("144.00")
    assert len(plan.stops) == 1


def test_buys_only_enough_to_reach_a_cheaper_station() -> None:
    candidates = [
        make_candidate(1, 40_000, "4.000"),
        make_candidate(2, 60_000, "3.000"),
    ]
    purchases = plan_purchases(candidates, route_length=100_000)
    # Arrive at mile 400 with 100 mi left; buy 100 mi to reach the cheaper station at 600,
    # then buy the remaining 400 mi there.
    assert bought(purchases) == [(1, 10_000), (2, 40_000)]


def test_fills_up_when_nothing_cheaper_is_in_range() -> None:
    candidates = [
        make_candidate(1, 40_000, "3.000"),
        make_candidate(2, 80_000, "4.000"),
    ]
    purchases = plan_purchases(candidates, route_length=130_000)
    # Fill to 500 mi at the cheap station (reach 900), then top up only what is needed.
    assert bought(purchases) == [(1, 40_000), (2, 40_000)]


def test_equal_cost_plans_prefer_fewer_stops() -> None:
    candidates = [
        make_candidate(1, 40_000, "3.000"),
        make_candidate(2, 60_000, "3.500"),
        make_candidate(3, 80_000, "3.500"),
    ]
    purchases = plan_purchases(candidates, route_length=130_000, stop_cost=FREE)
    # Buying the last 400 mi at stations 2 and 3 costs the same with one more stop.
    assert bought(purchases) == [(1, 40_000), (3, 40_000)]


def test_stations_that_buy_nothing_are_not_stops() -> None:
    candidates = [
        make_candidate(1, 10_000, "5.000"),
        make_candidate(2, 30_000, "4.000"),
        make_candidate(3, 45_000, "3.000"),
    ]
    purchases = plan_purchases(candidates, route_length=80_000)
    assert bought(purchases) == [(3, 30_000)]


def test_stations_at_the_origin_and_destination_are_handled() -> None:
    candidates = [
        make_candidate(1, 0, "3.000"),
        make_candidate(2, 50_000, "2.000"),
        make_candidate(3, 60_000, "1.000"),
    ]
    purchases = plan_purchases(candidates, route_length=60_000)
    # Nothing is bought at the origin (full tank) or at the destination.
    assert bought(purchases) == [(2, 10_000)]


def test_duplicate_positions_buy_at_the_cheapest() -> None:
    candidates = [make_candidate(1, 30_000, "4.000"), make_candidate(2, 30_000, "3.000")]
    purchases = plan_purchases(candidates, route_length=60_000)
    assert bought(purchases) == [(2, 10_000)]


def test_free_stops_take_even_the_smallest_saving() -> None:
    # A 3-unit tank. Buying the last unit at station 2 saves 0.001 of a price unit over buying
    # it at station 1: tiny, but the extra stop is free, so it is taken.
    candidates = [make_candidate(1, 2, "3.001"), make_candidate(2, 4, "3.000")]
    purchases = plan_purchases(candidates, route_length=5, capacity=3, stop_cost=FREE)
    assert bought(purchases) == [(1, 1), (2, 1)]


def test_identical_stations_tie_to_the_lowest_id() -> None:
    candidates = [
        make_candidate(1, 3, "3.001"),
        make_candidate(3, 4, "2.999"),
        make_candidate(2, 4, "2.999"),
    ]
    purchases = plan_purchases(candidates, route_length=5, capacity=3, stop_cost=FREE)
    # Arriving empty at station 1, it buys just enough for the cheaper pair, which tie.
    assert bought(purchases) == [(1, 1), (2, 1)]


def test_the_input_order_does_not_change_the_plan() -> None:
    candidates = [
        make_candidate(station_id, position, "3.500")
        for station_id, position in enumerate(range(10_000, 150_000, 10_000), 1)
    ]
    expected = plan_purchases(candidates, 160_000)
    assert plan_purchases(candidates[::-1], 160_000) == expected
    assert plan_purchases(candidates[5:] + candidates[:5], 160_000) == expected


def test_prices_with_many_decimals_are_exact() -> None:
    candidates = [
        make_candidate(1, 30_000, "3.12345678"),
        make_candidate(2, 30_000, "3.12345677"),
    ]
    purchases = plan_purchases(candidates, 60_000, stop_cost=Decimal("0.00000001"))
    assert bought(purchases) == [(2, 10_000)]


@pytest.mark.parametrize("stop_cost", [FREE, STOP_COST])
def test_production_size_cross_country_plan(stop_cost: Decimal) -> None:
    prices = {
        1: (25_000, "3.459"),
        2: (48_000, "3.899"),
        3: (61_000, "3.199"),
        4: (90_000, "3.649"),
        5: (105_000, "3.299"),
        6: (140_000, "4.109"),
        7: (152_000, "3.999"),
        8: (190_000, "3.559"),
        9: (230_000, "3.799"),
        10: (262_000, "4.299"),
    }
    candidates = [make_candidate(sid, pos, price) for sid, (pos, price) in prices.items()]
    length = 277_560

    purchases = plan_purchases(candidates, length, stop_cost=stop_cost)

    # Six stops is the fewest that cover 2,275.6 mi beyond the first tank with these stations.
    assert bought(purchases) == [
        (1, 11_000),
        (3, 50_000),
        (5, 44_000),
        (7, 35_000),
        (8, 50_000),
        (9, 37_560),
    ]
    assert sum(p.range_hundredths for p in purchases) == length - TANK_CAPACITY
    assert objective(purchases, stop_cost) == best_possible(
        candidates, length, TANK_CAPACITY, stop_cost
    )


@pytest.mark.parametrize("stop_cost", [FREE, STOP_COST])
def test_production_size_plan_with_a_cheap_station_right_after_the_range(
    stop_cost: Decimal,
) -> None:
    candidates = [
        make_candidate(1, 49_999, "3.900"),
        make_candidate(2, 50_001, "2.900"),
        make_candidate(3, 99_000, "3.100"),
        make_candidate(4, 100_002, "4.500"),
    ]
    length = 140_000

    purchases = plan_purchases(candidates, length, stop_cost=stop_cost)

    # The 0.01-mile top-up at station 1 is the only way to reach the cheap station 2.
    assert bought(purchases) == [(1, 1), (2, 50_000), (3, 39_999)]
    assert objective(purchases, stop_cost) == best_possible(
        candidates, length, TANK_CAPACITY, stop_cost
    )


@pytest.mark.parametrize(
    ("candidates", "length", "capacity", "stop_cost", "message"),
    [
        ([], -1, 10, FREE, "route_length"),
        ([], 10, 0, FREE, "capacity"),
        ([], 10, 10, Decimal("-0.01"), "stop_cost"),
        ([], 10, 10, Decimal("Infinity"), "stop_cost"),
        ([], 10, 10, Decimal("NaN"), "stop_cost"),
        ([make_candidate(1, -1)], 10, 10, FREE, "on the route"),
        ([make_candidate(1, 11)], 10, 10, FREE, "on the route"),
    ],
)
def test_rejects_invalid_input(
    candidates: list[Candidate], length: int, capacity: int, stop_cost: Decimal, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        plan_purchases(candidates, length, capacity, stop_cost)


Instance = tuple[list[Candidate], int, int, Decimal]


@st.composite
def instances(draw: st.DrawFn) -> Instance:
    capacity = draw(st.integers(min_value=5, max_value=500))
    # Hypothesis favours small integers; counting back from five tanks keeps most trips longer
    # than one tank, so most examples have to buy fuel.
    length = 5 * capacity - draw(st.integers(min_value=0, max_value=5 * capacity))
    awkward = [0, length, *(k * capacity + d for k in range(1, 5) for d in (-1, 0, 1))]
    position = st.one_of(
        st.sampled_from([p for p in awkward if 0 <= p <= length]),
        st.integers(min_value=0, max_value=length),
    )
    price = st.one_of(
        st.sampled_from(["3.000", "3.100", "3.200"]).map(Decimal),
        st.decimals(min_value=Decimal("2.5"), max_value=Decimal("6.5"), places=3),
    )
    pairs = draw(st.lists(st.tuples(position, price), max_size=16))
    if draw(st.booleans()):
        # A chain of stations no more than a tank apart makes the trip feasible.
        spacing = capacity - draw(st.integers(min_value=0, max_value=capacity * 3 // 4))
        chain = range(draw(st.integers(0, spacing)), length + 1, spacing)
        chain_prices = draw(st.lists(price, min_size=len(chain), max_size=len(chain)))
        pairs += zip(chain, chain_prices, strict=True)
    candidates = [make_candidate(i, pos, cost) for i, (pos, cost) in enumerate(pairs, 1)]
    # From free up to about the price of a tank, so a stop is sometimes worth it, sometimes not.
    tank_dollars = Decimal(capacity * 4) / HUNDREDTHS_PER_GALLON
    stop_cost = draw(
        st.one_of(
            st.just(FREE),
            st.just(Decimal("0.001")),
            st.decimals(min_value=0, max_value=tank_dollars, places=3),
        )
    )
    return candidates, length, capacity, stop_cost


@settings(max_examples=2_000)
@given(instances())
@example(([], 0, 5, FREE))
@example(([make_candidate(1, 5, "3.000")], 10, 5, FREE))
@example(([make_candidate(1, 5, "3.000")], 11, 5, FREE))
@example(([make_candidate(1, 5, "3.000")], 11, 5, Decimal(1)))
def test_matches_the_exact_dynamic_programme(instance: Instance) -> None:
    candidates, length, capacity, stop_cost = instance
    expected = best_possible(candidates, length, capacity, stop_cost)

    try:
        purchases = plan_purchases(candidates, length, capacity, stop_cost)
    except NoFeasiblePlanError as error:
        event("infeasible")
        assert expected is None
        _assert_real_gap(error, candidates, length, capacity)
        return

    event(f"feasible, {min(len(purchases), 3)}{'+' if len(purchases) >= 3 else ''} stops")
    event("free stops" if stop_cost == 0 else "paid stops")
    assert expected is not None
    assert objective(purchases, stop_cost) == expected
    _assert_fuel_never_runs_out_or_overflows(purchases, length, capacity)
    assert sum(p.range_hundredths for p in purchases) == max(0, length - capacity)
    assert all(p.range_hundredths > 0 for p in purchases)
    for reordered in (
        candidates[::-1],
        candidates[len(candidates) // 2 :] + candidates[: len(candidates) // 2],
    ):
        assert plan_purchases(reordered, length, capacity, stop_cost) == purchases


def _assert_real_gap(
    error: NoFeasiblePlanError, candidates: Sequence[Candidate], length: int, capacity: int
) -> None:
    positions = sorted({0, *(c.position for c in candidates)})
    assert error.gap_start in positions
    assert error.gap_end - error.gap_start > capacity
    assert error.gap_end in {*positions, length}
    assert not any(error.gap_start < p < error.gap_end for p in positions)
    # It is the first such gap from the origin.
    earlier = itertools.pairwise([p for p in positions if p <= error.gap_start])
    assert all(b - a <= capacity for a, b in earlier)


def _assert_fuel_never_runs_out_or_overflows(
    purchases: Sequence[Purchase], length: int, capacity: int
) -> None:
    fuel, here = capacity, 0
    for purchase in purchases:
        assert purchase.candidate.position > here
        fuel -= purchase.candidate.position - here
        assert fuel >= 0
        fuel += purchase.range_hundredths
        assert fuel <= capacity
        here = purchase.candidate.position
    assert fuel - (length - here) >= 0
