from django.core.checks import run_checks
from django.test import override_settings


def _planner_errors() -> list[str]:
    return [
        message.id
        for message in run_checks(include_deployment_checks=True)
        if message.id and message.id.startswith("planner.")
    ]


def test_configured_openrouteservice_passes() -> None:
    assert _planner_errors() == []


@override_settings(ROUTING_PROVIDER="ors", ORS_API_KEY="")
def test_openrouteservice_without_a_key_is_a_configuration_error() -> None:
    assert _planner_errors() == ["planner.E001"]


@override_settings(ROUTING_PROVIDER="ors", ORS_API_KEY="")
def test_missing_key_does_not_block_commands_that_never_route() -> None:
    assert not [message for message in run_checks() if message.id == "planner.E001"]


@override_settings(ROUTING_PROVIDER="osrm", ORS_API_KEY="")
def test_osrm_needs_no_key() -> None:
    assert _planner_errors() == []
