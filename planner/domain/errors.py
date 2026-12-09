"""Failures the domain reports. Subclasses of DomainError map to API error codes;
OutOfRangeError signals a caller or configuration bug."""

from typing import Literal

from planner.domain.constants import HUNDREDTHS_PER_MILE

Endpoint = Literal["start", "finish"]


class DomainError(Exception):
    """Base class for domain failures."""


class DegenerateRouteError(DomainError):
    """The route geometry is unusable: too few points, non-numeric or out-of-range values."""

    def __init__(self) -> None:
        super().__init__("The route needs at least two numeric, in-range [lon, lat] points.")


class SameLocationError(DomainError):
    """The route has no length: both ends sit on the same road point."""

    def __init__(self) -> None:
        super().__init__("The route has zero length.")


class NoFeasiblePlanError(DomainError):
    """A stretch of the route longer than the tank range has no fuel station."""

    def __init__(self, gap_start: int, gap_end: int) -> None:
        self.gap_start = gap_start
        self.gap_end = gap_end
        super().__init__(
            f"No fuel station between mile {self.gap_start_miles:.2f} "
            f"and mile {self.gap_end_miles:.2f}."
        )

    @property
    def gap_start_miles(self) -> float:
        return self.gap_start / HUNDREDTHS_PER_MILE

    @property
    def gap_end_miles(self) -> float:
        return self.gap_end / HUNDREDTHS_PER_MILE


class RouteNotFoundError(DomainError):
    """No drivable route joins the two points (an island, for example)."""

    def __init__(self) -> None:
        super().__init__("No drivable route joins the start and the finish.")


class RouteTooLongError(DomainError):
    """The routing provider refuses routes this long."""

    def __init__(self) -> None:
        super().__init__("The route is longer than the routing provider allows.")


class LocationNotRoutableError(DomainError):
    """No road lies within the snapping radius of one end; `end` is None when the provider did
    not say which."""

    def __init__(self, end: Endpoint | None) -> None:
        self.end = end
        where = f"the {end}" if end else "one of the locations"
        super().__init__(f"No road was found near {where}.")


class LocationNotFoundError(DomainError):
    """No US place matches the typed location."""

    def __init__(self) -> None:
        super().__init__("No US location matches the query.")


class OutOfRangeError(ValueError):
    def __init__(self, name: str, value: object, expected: str) -> None:
        super().__init__(f"{name} must be {expected}, got {value!r}.")
