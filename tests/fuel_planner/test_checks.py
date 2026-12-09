from django.core.checks import run_checks
from django.test import override_settings


@override_settings(ALLOWED_HOSTS=["api.example.com"])
def test_deploy_checks_flag_only_the_env_driven_transport_settings() -> None:
    # HSTS and the HTTPS redirect depend on how the service is fronted, so they stay env choices.
    reported = {
        message.id
        for message in run_checks(include_deployment_checks=True)
        if not message.is_silenced()
    }
    assert reported == {"security.W004", "security.W008"}
