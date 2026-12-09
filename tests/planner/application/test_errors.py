import pytest

from planner.application.errors import (
    GeocoderUnavailableError,
    UpstreamError,
    UpstreamTimeoutError,
    UpstreamUnavailableError,
)


def test_upstream_errors_name_the_service_only() -> None:
    assert str(UpstreamError("osrm")) == "The osrm service failed or returned an unusable answer."
    assert str(UpstreamTimeoutError("osrm")) == "The osrm service did not answer in time."
    assert str(UpstreamUnavailableError("osrm")) == "The osrm service is not available right now."


def test_unavailable_carries_an_optional_retry_hint() -> None:
    assert UpstreamUnavailableError("ors").retry_after is None
    assert UpstreamUnavailableError("ors", retry_after=30).retry_after == 30


@pytest.mark.parametrize("seconds", [0, -5])
def test_retry_hint_is_at_least_one_second(seconds: int) -> None:
    assert UpstreamUnavailableError("ors", retry_after=seconds).retry_after == 1


def test_geocoder_unavailable_suggests_offline_forms() -> None:
    message = str(GeocoderUnavailableError())
    assert "City, ST" in message
    assert "lat,lng" in message
