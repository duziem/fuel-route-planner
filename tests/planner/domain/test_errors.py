import pytest

from planner.domain.errors import (
    DomainError,
    Endpoint,
    EndsTooCloseError,
    LocationNotFoundError,
    LocationNotRoutableError,
    LocationOutsideUsaError,
    RouteNotFoundError,
    RouteTooLongError,
    SameLocationError,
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


def test_location_errors_name_their_end() -> None:
    assert LocationNotFoundError().end is None
    assert LocationNotFoundError("finish").end == "finish"
    outside = LocationOutsideUsaError("start")
    assert outside.end == "start"
    assert str(outside) == (
        "The start is outside the 50 US states and DC. Points on the Great Lakes, bays or "
        "coastal water count as outside."
    )


def test_ends_too_close_is_a_same_location_failure() -> None:
    error = EndsTooCloseError(0.1)
    assert isinstance(error, SameLocationError)
    assert str(error) == "The start and the finish are less than 0.1 mi apart."
    assert str(SameLocationError()) == "The route has zero length."
