import pytest

from planner.domain.errors import (
    DomainError,
    Endpoint,
    LocationNotFoundError,
    LocationNotRoutableError,
    RouteNotFoundError,
    RouteTooLongError,
)


def test_routing_outcomes_are_domain_errors() -> None:
    for error in (
        RouteNotFoundError(),
        RouteTooLongError(),
        LocationNotRoutableError("start"),
        LocationNotFoundError(),
    ):
        assert isinstance(error, DomainError)


@pytest.mark.parametrize("end", ["start", "finish", None])
def test_unroutable_location_names_the_end(end: Endpoint | None) -> None:
    error = LocationNotRoutableError(end)
    assert error.end == end
    if end:
        assert end in str(error)
