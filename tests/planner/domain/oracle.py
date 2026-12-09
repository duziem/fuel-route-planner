import math
from collections.abc import Sequence
from fractions import Fraction

INFINITY = float("inf")

Costs = list[int | float]  # exact integer costs; INFINITY marks an unreachable fuel level


def cheapest_cost(
    stations: Sequence[tuple[int, Fraction]], length: int, capacity: int
) -> Fraction | None:
    """Exact minimum spend (price x range bought) for the 1-D refuelling problem, or None when
    no plan exists. Dynamic programme over every integer fuel level; buying at a station uses a
    running prefix minimum: best[g] = g*p + min over f <= g of (cost[f] - f*p).

    Prices are scaled to integers by their common denominator so the arithmetic stays exact
    and fast."""
    scale = math.lcm(*(price.denominator for _, price in stations))
    best: Costs = [INFINITY] * (capacity + 1)
    best[capacity] = 0
    here = 0
    for position, price in sorted(stations):
        best = _buy(_drive(best, position - here), int(price * scale))
        here = position
    reachable = [int(cost) for cost in _drive(best, length - here) if cost != INFINITY]
    return Fraction(min(reachable), scale) if reachable else None


def _drive(best: Costs, distance: int) -> Costs:
    arrived: Costs = [INFINITY] * len(best)
    for fuel in range(distance, len(best)):
        arrived[fuel - distance] = best[fuel]
    return arrived


def _buy(arrived: Costs, price: int) -> Costs:
    bought: Costs = [INFINITY] * len(arrived)
    running: int | float = INFINITY
    for fuel, cost in enumerate(arrived):
        running = min(running, cost - fuel * price)
        bought[fuel] = running + fuel * price
    return bought
