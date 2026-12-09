"""Cheapest refuelling plan along a route, exact for the one-dimensional model.

Positions and fuel are integer hundredths of a mile of range. The vehicle leaves the origin
with a full tank, modelled as a virtual station at position 0 that is never cheaper than a
real one. At each stop:

1. If the fuel on board reaches the destination, stop.
2. If a cheaper station is within range, buy just enough to reach the first one.
3. Otherwise, if the destination is within range, buy just enough to reach it.
4. Otherwise fill up and drive to the cheapest station within range (the farthest on ties).
"""

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from planner.domain.constants import TANK_CAPACITY
from planner.domain.errors import NoFeasiblePlanError, OutOfRangeError
from planner.domain.models import Candidate

_ORIGIN_PRICE = Decimal("Infinity")


@dataclass(frozen=True, slots=True)
class Purchase:
    candidate: Candidate
    range_hundredths: int  # fuel bought, in hundredths of a mile of driving


@dataclass(frozen=True, slots=True)
class _Stops:
    positions: list[int]  # index 0 is the origin
    prices: list[Decimal]


def plan_purchases(
    candidates: Sequence[Candidate], route_length: int, capacity: int = TANK_CAPACITY
) -> list[Purchase]:
    """Purchases (only those > 0) of the cheapest plan, in route order.

    Raises NoFeasiblePlanError when a stretch longer than `capacity` has no station.
    """
    _validate(candidates, route_length, capacity)
    ordered = sorted(candidates, key=lambda c: (c.position, c.station.price, c.station.id))
    stops = _Stops(
        positions=[0, *(c.position for c in ordered)],
        prices=[_ORIGIN_PRICE, *(c.station.price for c in ordered)],
    )
    purchases: list[Purchase] = []
    here, fuel = 0, capacity
    while route_length - stops.positions[here] > fuel:
        amount, target = _next_leg(stops, here, fuel, route_length, capacity)
        if amount > 0:
            # The origin never buys: it starts full and nothing is cheaper to reach.
            purchases.append(Purchase(ordered[here - 1], amount))
        if target is None:
            break
        fuel += amount - (stops.positions[target] - stops.positions[here])
        here = target
    return purchases


def _next_leg(
    stops: _Stops, here: int, fuel: int, route_length: int, capacity: int
) -> tuple[int, int | None]:
    """How much to buy at `here` and which stop to drive to next (None: the destination)."""
    position, price = stops.positions[here], stops.prices[here]
    in_range = range(here + 1, bisect_right(stops.positions, position + capacity))
    cheaper = next((j for j in in_range if stops.prices[j] < price), None)
    if cheaper is not None:
        return max(0, stops.positions[cheaper] - position - fuel), cheaper
    if route_length - position <= capacity:
        return route_length - position - fuel, None
    if not in_range:
        next_position = (
            stops.positions[here + 1] if here + 1 < len(stops.positions) else route_length
        )
        raise NoFeasiblePlanError(gap_start=position, gap_end=next_position)
    cheapest = min(in_range, key=lambda j: (stops.prices[j], -j))
    return capacity - fuel, cheapest


def _validate(candidates: Sequence[Candidate], route_length: int, capacity: int) -> None:
    if route_length < 0:
        raise OutOfRangeError("route_length", route_length, "zero or more")
    if capacity <= 0:
        raise OutOfRangeError("capacity", capacity, "positive")
    outside = [c.position for c in candidates if not 0 <= c.position <= route_length]
    if outside:
        raise OutOfRangeError("candidate.position", outside[:5], "on the route")
