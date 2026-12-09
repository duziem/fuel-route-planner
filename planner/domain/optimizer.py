"""Cheapest refuelling plan along a route when every stop has a fixed cost.

Positions and fuel are integer hundredths of a mile of range, and the vehicle leaves the origin
with a full tank. A plan is chosen by its fuel bill plus `stop_cost` for each stop, then by the
fewest stops. The stop cost only chooses the plan; it is not money spent on fuel.

Some optimal plan stops only to fill the tank or to buy just enough to reach its next stop, or
the destination, empty: for a fixed set of stops, the fuel-only optimum buys in exactly those
two ways. So the tank on arrival at a stop is either empty or full less the distance from the
last fill-up, and a dynamic programme over those two states, worked back from the destination,
is exact.
"""

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from planner.domain.constants import HUNDREDTHS_PER_GALLON, STOP_COST, TANK_CAPACITY
from planner.domain.errors import NoFeasiblePlanError, OutOfRangeError
from planner.domain.models import Candidate

_FILL = -1  # the stop fills the tank; otherwise a choice names the stop reached empty

# The next stop and what it buys (_FILL or the stop it reaches empty); None: no more stops.
type _Choice = tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class Purchase:
    candidate: Candidate
    range_hundredths: int  # fuel bought, in hundredths of a mile of driving


def plan_purchases(
    candidates: Sequence[Candidate],
    route_length: int,
    capacity: int = TANK_CAPACITY,
    stop_cost: Decimal = STOP_COST,
) -> list[Purchase]:
    """Purchases (each > 0) of the cheapest plan, in route order.

    Raises NoFeasiblePlanError when a stretch longer than `capacity` has no station.
    """
    _validate(candidates, route_length, capacity, stop_cost)
    ordered = sorted(candidates, key=lambda c: (c.position, c.station.price, c.station.id))
    positions = [*(c.position for c in ordered), route_length]
    _check_gaps(positions, capacity)
    if route_length <= capacity:
        return []
    plan = _Plan(ordered, positions, capacity, stop_cost)
    return [Purchase(ordered[stop], amount) for stop, amount in plan.purchases()]


class _Plan:
    """The cheapest cost from each of the two arrival states, and the choices that achieve it.

    Index n (one past the last station) is the destination. `empty[j]` is the cost onward from
    arriving at station j with an empty tank; `full[i]` the cost onward from leaving station i
    with a full tank. A cost is objective x (n + 1) + stops in exact integers, so comparing two
    costs compares objectives first, then the number of stops.
    """

    def __init__(
        self, ordered: Sequence[Candidate], positions: list[int], capacity: int, stop_cost: Decimal
    ) -> None:
        n = len(ordered)
        prices = [c.station.price for c in ordered]
        stop_charge = stop_cost * HUNDREDTHS_PER_GALLON  # per stop, in price x hundredths
        scale = _integer_scale([*prices, stop_charge])
        weight = n + 1
        self.n = n
        self.capacity = capacity
        self.positions = positions
        self.prices = [_scaled(price, scale) * weight for price in prices]
        self.stop = _scaled(stop_charge, scale) * weight + 1
        self.after = [bisect_right(positions, p) for p in positions[:n]]
        self.reach = [bisect_right(positions, p + capacity) for p in positions[:n]]
        self.empty = [0] * (n + 1)
        self.empty_choice = [_FILL] * n
        self.full = [0] * n
        self.full_choice: list[_Choice] = [None] * n
        # targets[j][g - after[j]]: the cheapest (cost, target) for buying at j just enough to
        # arrive empty at stop g or any later stop within j's tank.
        self.targets: list[list[tuple[int, int]]] = [[] for _ in range(n)]
        for j in range(n - 1, -1, -1):
            self.full[j], self.full_choice[j] = self._leave_full(j)
            self.targets[j] = self._cheapest_targets(j)
            self.empty[j], self.empty_choice[j] = self._arrive_empty(j)
        self.start = self._leave_full_from(
            0, bisect_right(positions, 0), bisect_right(positions, capacity)
        )[1]

    def _leave_full(self, i: int) -> tuple[int, _Choice]:
        return self._leave_full_from(self.positions[i], self.after[i], self.reach[i])

    def _leave_full_from(self, x: int, first: int, beyond: int) -> tuple[int, _Choice]:
        """Leaving x with a full tank; stations first..beyond-1 are ahead within the tank."""
        dry = x + self.capacity
        if self.positions[-1] <= dry:
            return 0, None
        best, choice = 0, None
        for m in range(first, beyond):
            fill = self.stop + self.prices[m] * (self.positions[m] - x) + self.full[m]
            if choice is None or fill < best:
                best, choice = fill, (m, _FILL)
            # Arriving with fuel to `dry`, a top-up must reach a stop past it to buy anything.
            if beyond < self.reach[m]:
                cost, target = self.targets[m][beyond - self.after[m]]
                top_up = self.stop + cost - self.prices[m] * dry
                if top_up < best:
                    best, choice = top_up, (m, target)
        return best, choice

    def _cheapest_targets(self, j: int) -> list[tuple[int, int]]:
        price = self.prices[j]
        cheapest: list[tuple[int, int]] = []
        current: tuple[int, int] | None = None
        for g in range(self.reach[j] - 1, self.after[j] - 1, -1):
            cost = price * self.positions[g] + self.empty[g]
            if current is None or cost <= current[0]:
                current = (cost, g)
            cheapest.append(current)
        cheapest.reverse()
        return cheapest

    def _arrive_empty(self, j: int) -> tuple[int, int]:
        best, choice = self.prices[j] * self.capacity + self.full[j], _FILL
        if self.targets[j]:
            cost, target = self.targets[j][0]
            top_up = cost - self.prices[j] * self.positions[j]
            if top_up < best:
                best, choice = top_up, target
        return self.stop + best, choice

    def purchases(self) -> list[tuple[int, int]]:
        """(station index, amount) for each stop, following the recorded choices."""
        bought: list[tuple[int, int]] = []
        filled_at, choice = 0, self.start
        while choice is not None:
            stop, target = choice
            if target == _FILL:
                bought.append((stop, self.positions[stop] - filled_at))
                filled_at, choice = self.positions[stop], self.full_choice[stop]
                continue
            bought.append((stop, self.positions[target] - filled_at - self.capacity))
            while target < self.n and self.empty_choice[target] != _FILL:
                following = self.empty_choice[target]
                bought.append((target, self.positions[following] - self.positions[target]))
                target = following
            if target == self.n:
                break
            bought.append((target, self.capacity))
            filled_at, choice = self.positions[target], self.full_choice[target]
        return bought


def _integer_scale(amounts: Sequence[Decimal]) -> int:
    """A power of ten that makes every amount a whole number."""
    decimals = max([0, *(-int(a.as_tuple().exponent) for a in amounts)])
    return int(10**decimals)


def _scaled(amount: Decimal, scale: int) -> int:
    # Through Fraction, so the product is exact whatever Decimal's context precision.
    return int(Fraction(amount) * scale)


def _check_gaps(positions: list[int], capacity: int) -> None:
    """Raises on the first stretch, from the origin on, that no tank can cover."""
    previous = 0
    for position in positions:
        if position - previous > capacity:
            raise NoFeasiblePlanError(gap_start=previous, gap_end=position)
        previous = position


def _validate(
    candidates: Sequence[Candidate], route_length: int, capacity: int, stop_cost: Decimal
) -> None:
    if route_length < 0:
        raise OutOfRangeError("route_length", route_length, "zero or more")
    if capacity <= 0:
        raise OutOfRangeError("capacity", capacity, "positive")
    if not (stop_cost.is_finite() and stop_cost >= 0):
        raise OutOfRangeError("stop_cost", stop_cost, "a finite amount, zero or more")
    outside = [c.position for c in candidates if not 0 <= c.position <= route_length]
    if outside:
        raise OutOfRangeError("candidate.position", outside[:5], "on the route")
