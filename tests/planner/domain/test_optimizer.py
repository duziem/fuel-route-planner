from collections.abc import Sequence
from decimal import Decimal
from fractions import Fraction

import pytest
from hypothesis import event, example, given, settings
from hypothesis import strategies as st

from planner.domain.constants import TANK_CAPACITY
from planner.domain.errors import NoFeasiblePlanError
from planner.domain.models import Candidate
from planner.domain.optimizer import Purchase, plan_purchases

from .factories import make_candidate
from .oracle import cheapest_cost


def bought(purchases: Sequence[Purchase]) -> list[tuple[int, int]]:
    return [(p.candidate.station.id, p.range_hundredths) for p in purchases]


def spend(purchases: Sequence[Purchase]) -> Fraction:
    return sum(
        (Fraction(p.candidate.station.price) * p.range_hundredths for p in purchases), Fraction(0)
    )


def test_trip_shorter_than_the_range_needs_no_fuel() -> None:
    candidates = [make_candidate(1, 10_000, "2.000")]
    assert plan_purchases(candidates, route_length=49_999) == []


def test_trip_of_exactly_the_range_needs_no_fuel() -> None:
    assert plan_purchases([make_candidate(1, 10_000)], route_length=50_000) == []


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


def test_final_gap_to_the_destination_is_reported() -> None:
    with pytest.raises(NoFeasiblePlanError) as raised:
        plan_purchases([make_candidate(1, 30_000)], route_length=90_000)
    assert (raised.value.gap_start, raised.value.gap_end) == (30_000, 90_000)


def test_buys_only_enough_to_reach_the_first_cheaper_station() -> None:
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


def test_equal_prices_prefer_the_farthest_station() -> None:
    candidates = [
        make_candidate(1, 40_000, "3.000"),
        make_candidate(2, 60_000, "3.500"),
        make_candidate(3, 80_000, "3.500"),
    ]
    purchases = plan_purchases(candidates, route_length=130_000)
    # Targeting the nearer 3.500 station would cost the same with one more stop.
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


def test_production_size_cross_country_plan() -> None:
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

    purchases = plan_purchases(candidates, length)

    assert bought(purchases) == [
        (1, 11_000),
        (3, 50_000),
        (5, 44_000),
        (7, 35_000),
        (8, 50_000),
        (9, 37_560),
    ]
    assert sum(p.range_hundredths for p in purchases) == length - TANK_CAPACITY
    assert spend(purchases) == cheapest_cost(_oracle_input(candidates), length, TANK_CAPACITY)


def test_production_size_plan_with_a_cheap_station_right_after_the_range() -> None:
    candidates = [
        make_candidate(1, 49_999, "3.900"),
        make_candidate(2, 50_001, "2.900"),
        make_candidate(3, 99_000, "3.100"),
        make_candidate(4, 100_002, "4.500"),
    ]
    length = 140_000

    purchases = plan_purchases(candidates, length)

    assert bought(purchases) == [(1, 1), (2, 50_000), (3, 39_999)]
    assert spend(purchases) == cheapest_cost(_oracle_input(candidates), length, TANK_CAPACITY)


@pytest.mark.parametrize(
    ("candidates", "length", "capacity", "message"),
    [
        ([], -1, 10, "route_length"),
        ([], 10, 0, "capacity"),
        ([make_candidate(1, -1)], 10, 10, "on the route"),
        ([make_candidate(1, 11)], 10, 10, "on the route"),
    ],
)
def test_rejects_invalid_input(
    candidates: list[Candidate], length: int, capacity: int, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        plan_purchases(candidates, length, capacity)


def _oracle_input(candidates: Sequence[Candidate]) -> list[tuple[int, Fraction]]:
    return [(c.position, Fraction(c.station.price)) for c in candidates]


@st.composite
def instances(draw: st.DrawFn) -> tuple[list[Candidate], int, int]:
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
    return candidates, length, capacity


@settings(max_examples=2_000)
@given(instances())
@example(([], 0, 5))
@example(([make_candidate(1, 5, "3.000")], 10, 5))
@example(([make_candidate(1, 5, "3.000")], 11, 5))
def test_matches_the_exact_dynamic_programme(instance: tuple[list[Candidate], int, int]) -> None:
    candidates, length, capacity = instance
    expected = cheapest_cost(_oracle_input(candidates), length, capacity)

    try:
        purchases = plan_purchases(candidates, length, capacity)
    except NoFeasiblePlanError as error:
        event("infeasible")
        assert expected is None
        _assert_real_gap(error, candidates, length, capacity)
        return

    event(f"feasible, {min(len(purchases), 3)}{'+' if len(purchases) >= 3 else ''} stops")
    assert expected is not None
    assert spend(purchases) == expected
    _assert_fuel_never_runs_out_or_overflows(purchases, length, capacity)
    assert sum(p.range_hundredths for p in purchases) == max(0, length - capacity)
    assert all(p.range_hundredths > 0 for p in purchases)


def _assert_real_gap(
    error: NoFeasiblePlanError, candidates: Sequence[Candidate], length: int, capacity: int
) -> None:
    positions = sorted({0, *(c.position for c in candidates)})
    assert error.gap_start in positions
    assert error.gap_end - error.gap_start > capacity
    assert error.gap_end in {*positions, length}
    assert not any(error.gap_start < p < error.gap_end for p in positions)


def _assert_fuel_never_runs_out_or_overflows(
    purchases: Sequence[Purchase], length: int, capacity: int
) -> None:
    fuel, here = capacity, 0
    for purchase in purchases:
        fuel -= purchase.candidate.position - here
        assert fuel >= 0
        fuel += purchase.range_hundredths
        assert fuel <= capacity
        here = purchase.candidate.position
    assert fuel - (length - here) >= 0
