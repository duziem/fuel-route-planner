"""Gallons and money, in Decimal so every line item reconciles with the totals."""

from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal

from planner.domain.constants import HUNDREDTHS_PER_MILE, MILES_PER_GALLON, TANK_CAPACITY
from planner.domain.models import FuelPlan, FuelStop
from planner.domain.optimizer import Purchase

_HUNDREDTHS_PER_GALLON = HUNDREDTHS_PER_MILE * MILES_PER_GALLON
_GALLON_PRECISION = Decimal("0.001")
_CENT = Decimal("0.01")


def gallons_for(range_hundredths: int) -> Decimal:
    """Gallons that cover `range_hundredths` of a mile; exact at three decimals."""
    return (Decimal(range_hundredths) / _HUNDREDTHS_PER_GALLON).quantize(_GALLON_PRECISION)


def cost_for(gallons: Decimal, price: Decimal) -> Decimal:
    """Gallons times the full-precision price, rounded half up to the cent."""
    return (gallons * price).quantize(_CENT, rounding=ROUND_HALF_UP)


def format_price(price: Decimal) -> str:
    """The price without trailing zeros and never in scientific notation."""
    return format(price.normalize(), "f")


def build_fuel_plan(purchases: Sequence[Purchase], route_length: int) -> FuelPlan:
    stops = tuple(_fuel_stop(sequence, purchase) for sequence, purchase in enumerate(purchases, 1))
    return FuelPlan(
        stops=stops,
        total_cost=sum((stop.cost for stop in stops), Decimal("0.00")),
        total_gallons_purchased=sum((stop.gallons for stop in stops), Decimal("0.000")),
        total_gallons_consumed=gallons_for(route_length),
        starting_fuel_gallons=gallons_for(TANK_CAPACITY),
    )


def _fuel_stop(sequence: int, purchase: Purchase) -> FuelStop:
    gallons = gallons_for(purchase.range_hundredths)
    return FuelStop(
        sequence=sequence,
        candidate=purchase.candidate,
        gallons=gallons,
        cost=cost_for(gallons, purchase.candidate.station.price),
    )
