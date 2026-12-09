import pytest

from planner.application.deadline import REQUEST_DEADLINE_SECONDS, Deadline


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_remaining_time_counts_down_and_never_goes_negative() -> None:
    clock = FakeClock()
    deadline = Deadline(12.0, clock=clock)
    assert deadline.remaining() == 12.0
    assert not deadline.expired
    clock.now += 11.5
    assert deadline.remaining() == pytest.approx(0.5)
    clock.now += 1.0
    assert deadline.remaining() == 0.0
    assert deadline.expired


def test_expires_exactly_at_the_limit() -> None:
    clock = FakeClock()
    deadline = Deadline(1.0, clock=clock)
    clock.now += 1.0
    assert deadline.expired


@pytest.mark.parametrize("seconds", [0.0, -1.0, float("nan"), float("inf")])
def test_budget_must_be_a_positive_finite_number(seconds: float) -> None:
    with pytest.raises(ValueError, match="seconds"):
        Deadline(seconds)


def test_request_deadline_is_twelve_seconds() -> None:
    assert REQUEST_DEADLINE_SECONDS == 12.0
