"""The route plan use case: resolve both ends, then answer from the plan cache or compute the
plan from one routing call."""

import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Literal

from planner.application.deadline import REQUEST_DEADLINE_SECONDS, Deadline
from planner.application.locations import LocationResolver, ResolvedLocation
from planner.application.ports import (
    ComputedPlan,
    PlanCache,
    PlanKey,
    RouteResult,
    RoutingProfile,
    RoutingProvider,
    StationIndexSource,
    UpstreamBudget,
)
from planner.domain.constants import STOP_COST
from planner.domain.corridor import (
    DEFAULT_STEP_MILES,
    MAX_CORRIDOR_MILES,
    MIN_CORRIDOR_MILES,
    StationIndex,
)
from planner.domain.errors import (
    EndsTooCloseError,
    LocationNotRoutableError,
    NoFeasiblePlanError,
    OutOfRangeError,
    RouteNotFoundError,
    RouteTooLongError,
    SameLocationError,
)
from planner.domain.money import build_fuel_plan
from planner.domain.optimizer import plan_purchases

logger = logging.getLogger(__name__)

# Bump whenever the computation changes, so plans cached by older code become misses.
PLAN_CODE_VERSION = 2
SAME_LOCATION_MILES = 0.1
DEFAULT_SIMPLIFY_TOLERANCE_DEGREES = 0.0005  # ~50 m: invisible on the map, a fraction of the points
_FINGERPRINT_LENGTH = 16
_METRES_PER_MILE = 1609.344
# Failures fully determined by the plan key, so they are cached like plans.
_KEY_DETERMINED = (
    RouteNotFoundError,
    RouteTooLongError,
    LocationNotRoutableError,
    SameLocationError,
    NoFeasiblePlanError,
)


@dataclass(frozen=True, slots=True)
class PlanSettings:
    corridor_miles: float
    step_miles: float = DEFAULT_STEP_MILES
    simplify_tolerance_degrees: float = DEFAULT_SIMPLIFY_TOLERANCE_DEGREES

    def __post_init__(self) -> None:
        if not MIN_CORRIDOR_MILES <= self.corridor_miles <= MAX_CORRIDOR_MILES:
            raise OutOfRangeError(
                "corridor_miles",
                self.corridor_miles,
                f"between {MIN_CORRIDOR_MILES} and {MAX_CORRIDOR_MILES}",
            )
        if not self.step_miles > 0:
            raise OutOfRangeError("step_miles", self.step_miles, "positive")
        if not self.simplify_tolerance_degrees >= 0:
            raise OutOfRangeError(
                "simplify_tolerance_degrees", self.simplify_tolerance_degrees, "0 or more"
            )

    @property
    def fingerprint(self) -> str:
        """Identifies everything besides the key's other fields that a computed plan depends on."""
        fields = [
            PLAN_CODE_VERSION,
            str(STOP_COST),
            float(self.corridor_miles),
            float(self.step_miles),
            float(self.simplify_tolerance_degrees),
        ]
        digest = hashlib.sha256(json.dumps(fields).encode()).hexdigest()
        return digest[:_FINGERPRINT_LENGTH]


@dataclass
class PlanTrace:
    """What one execution did, filled in as it goes so it can be logged even on failure."""

    logical_calls: int = 0
    routing: RoutingProfile | None = None
    cache: Literal["hit", "miss"] | None = None
    start: ResolvedLocation | None = None
    finish: ResolvedLocation | None = None
    stops: int | None = None


@dataclass(frozen=True, slots=True)
class PlanResult:
    start: ResolvedLocation
    finish: ResolvedLocation
    plan: ComputedPlan
    routing: RoutingProfile
    corridor_miles: float
    cache_hit: bool
    external_calls: int


@dataclass(frozen=True, kw_only=True)
class PlanRoute:
    resolver: LocationResolver
    stations: StationIndexSource
    provider: RoutingProvider
    plan_cache: PlanCache
    directions_budget: UpstreamBudget
    settings: PlanSettings
    deadline_seconds: float = REQUEST_DEADLINE_SECONDS

    def execute(self, start_query: str, finish_query: str, trace: PlanTrace) -> PlanResult:
        deadline = Deadline(self.deadline_seconds)
        # Checked first so a server without station data spends no external call.
        dataset = self.stations.get()
        trace.start = start = self.resolver.resolve(start_query, "start", deadline, trace)
        trace.finish = finish = self.resolver.resolve(finish_query, "finish", deadline, trace)
        if start.location.distance_miles(finish.location) < SAME_LOCATION_MILES:
            raise EndsTooCloseError(SAME_LOCATION_MILES)
        trace.routing = routing = self.provider.profile
        key = PlanKey(
            routing, start.location, finish.location, dataset.checksum, self.settings.fingerprint
        )
        trace.cache = "hit"
        plan = self.plan_cache.get(key)  # re-raises a cached failure, which is a hit too
        if plan is None:
            trace.cache = "miss"
            plan = self._compute(key, dataset.index, deadline, trace)
        trace.stops = len(plan.fuel_plan.stops)
        return PlanResult(
            start,
            finish,
            plan,
            routing,
            self.settings.corridor_miles,
            trace.cache == "hit",
            trace.logical_calls,
        )

    def _compute(
        self, key: PlanKey, index: StationIndex, deadline: Deadline, trace: PlanTrace
    ) -> ComputedPlan:
        self.directions_budget.acquire()
        trace.logical_calls += 1
        try:
            result = self.provider.route(key.start, key.finish, deadline)
            plan = compute_plan(result, index, self.settings)
        except _KEY_DETERMINED as failure:
            self.plan_cache.store_failure(key, failure)
            raise
        self.plan_cache.store(key, plan)
        return plan


def compute_plan(result: RouteResult, index: StationIndex, settings: PlanSettings) -> ComputedPlan:
    """The plan for a route, from the full geometry; only the map line is simplified."""
    route = result.route
    logger.info(
        "event=route_measured geometry_miles=%.1f provider_miles=%.1f points=%d",
        route.length_miles,
        result.provider_distance_metres / _METRES_PER_MILE,
        len(route.points),
    )
    candidates = index.match(route, settings.corridor_miles, settings.step_miles)
    length = route.length_hundredths
    fuel_plan = build_fuel_plan(plan_purchases(candidates, length), length)
    return ComputedPlan(
        line=route.simplified(settings.simplify_tolerance_degrees),
        distance_miles=route.length_miles,
        duration_seconds=result.duration_seconds,
        fuel_plan=fuel_plan,
    )
