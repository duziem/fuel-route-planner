from decimal import Decimal

import pytest

from planner.domain.money import build_fuel_plan, cost_for, format_price, gallons_for
from planner.domain.optimizer import Purchase

from .factories import make_candidate


def test_gallons_are_range_hundredths_over_a_thousand() -> None:
    assert gallons_for(1) == Decimal("0.001")
    assert gallons_for(47_820) == Decimal("47.820")
    assert str(gallons_for(50_000)) == "50.000"
    assert str(gallons_for(0)) == "0.000"


def test_cost_rounds_half_up_to_cents() -> None:
    # 1.000 gal x 2.345 = 2.345 exactly; banker's rounding would give 2.34.
    assert cost_for(Decimal("1.000"), Decimal("2.345")) == Decimal("2.35")
    assert cost_for(Decimal("1.000"), Decimal("2.344999")) == Decimal("2.34")
    assert cost_for(Decimal("0.001"), Decimal("3.899")) == Decimal("0.00")


def test_cost_uses_the_full_precision_price() -> None:
    assert cost_for(Decimal("47.820"), Decimal("3.89912345")) == Decimal("186.46")
    assert cost_for(Decimal("47.820"), Decimal("3.899")) == Decimal("186.45")


@pytest.mark.parametrize(
    ("price", "text"),
    [
        ("3.899", "3.899"),
        ("3.89900000", "3.899"),
        ("10.000", "10"),
        ("3.12345678", "3.12345678"),
        ("0.00000001", "0.00000001"),
        ("100", "100"),
    ],
)
def test_price_text_strips_trailing_zeros_without_exponents(price: str, text: str) -> None:
    assert format_price(Decimal(price)) == text


def test_fuel_plan_totals_are_the_sums_of_the_lines() -> None:
    purchases = [
        Purchase(make_candidate(7, 30_000, "3.12345678"), 12_345),
        Purchase(make_candidate(3, 70_000, "2.999"), 50_000),
        Purchase(make_candidate(9, 110_000, "4.0005"), 1),
    ]
    plan = build_fuel_plan(purchases, route_length=112_346)

    assert [stop.sequence for stop in plan.stops] == [1, 2, 3]
    assert [stop.station.id for stop in plan.stops] == [7, 3, 9]
    assert [stop.price for stop in plan.stops] == [
        Decimal("3.12345678"),
        Decimal("2.999"),
        Decimal("4.0005"),
    ]
    assert [stop.gallons for stop in plan.stops] == [
        Decimal("12.345"),
        Decimal("50.000"),
        Decimal("0.001"),
    ]
    assert [stop.cost for stop in plan.stops] == [
        Decimal("38.56"),
        Decimal("149.95"),
        Decimal("0.00"),
    ]
    assert plan.total_cost == Decimal("188.51")
    assert str(plan.total_gallons_purchased) == "62.346"
    assert str(plan.total_gallons_consumed) == "112.346"
    assert str(plan.starting_fuel_gallons) == "50.000"
    assert plan.starting_fuel_gallons + plan.total_gallons_purchased == plan.total_gallons_consumed


def test_empty_plan_has_zero_totals_with_their_precision() -> None:
    plan = build_fuel_plan([], route_length=20_000)
    assert plan.stops == ()
    assert str(plan.total_cost) == "0.00"
    assert str(plan.total_gallons_purchased) == "0.000"
    assert str(plan.total_gallons_consumed) == "20.000"
