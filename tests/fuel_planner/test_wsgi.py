import importlib

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings

from fuel_planner import wsgi


def test_wsgi_application_loads() -> None:
    assert callable(wsgi.application)


@override_settings(ROUTING_PROVIDER="ors", ORS_API_KEY="")
def test_server_refuses_to_start_without_routing_credentials() -> None:
    with pytest.raises(ImproperlyConfigured, match="ORS_API_KEY"):
        importlib.reload(wsgi)


@override_settings(ROUTING_PROVIDER="osrm", ORS_API_KEY="")
def test_server_starts_with_osrm_and_no_key() -> None:
    assert callable(importlib.reload(wsgi).application)
