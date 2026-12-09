import math
from collections.abc import Sequence
from fractions import Fraction

# (objective, stops) in exact integers; None marks an unreachable fuel level.
Costs = list[tuple[int, int] | None]


def cheapest(
    stations: Sequence[tuple[int, Fraction]], length: int, capacity: int, stop_cost: Fraction
) -> tuple[Fraction, int] | None:
    """Exact minimum of (spend + stop_cost per stop, then stops) for the 1-D refuelling problem,
    or None when no plan exists. Spend is price x range bought.

    Dynamic programme over every integer fuel level. At a station the vehicle either buys
    nothing or buys up to level g from a lower level f, which costs stop_cost + (g - f) * p; a
    running prefix minimum over f < g makes that one pass: min over f < g of (cost[f] - f*p).
    Amounts are scaled to integers by their common denominator so the arithmetic is exact."""
    scale = math.lcm(stop_cost.denominator, *(price.denominator for _, price in stations))
    stop = int(stop_cost * scale)
    best: Costs = [None] * (capacity + 1)
    best[capacity] = (0, 0)
    here = 0
    for position, price in sorted(stations):
        best = _buy(_drive(best, position - here), int(price * scale), stop)
        here = position
    reachable = [cost for cost in _drive(best, length - here) if cost is not None]
    if not reachable:
        return None
    objective, stops = min(reachable)
    return Fraction(objective, scale), stops


def _drive(best: Costs, distance: int) -> Costs:
    arrived: Costs = [None] * len(best)
    for fuel in range(distance, len(best)):
        arrived[fuel - distance] = best[fuel]
    return arrived


def _buy(arrived: Costs, price: int, stop: int) -> Costs:
    bought: Costs = list(arrived)
    running: tuple[int, int] | None = None  # min over lower levels of (cost - level * price)
    for fuel, cost in enumerate(arrived):
        if running is not None:
            refuelled = (running[0] + fuel * price + stop, running[1] + 1)
            current = bought[fuel]
            if current is None or refuelled < current:
                bought[fuel] = refuelled
        if cost is not None:
            shifted = (cost[0] - fuel * price, cost[1])
            if running is None or shifted < running:
                running = shifted
    return bought
