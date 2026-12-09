import importlib
import sys
from pathlib import Path
from types import ModuleType

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings
from pytest_django import DjangoAssertNumQueries

from planner import composition
from planner.composition import station_index_source
from planner.infrastructure.data_loading.loader import ReferenceFiles, load_reference_data

# Starting the application builds the station index, which reads the database.
pytestmark = pytest.mark.django_db

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "reference_data"


def start() -> ModuleType:
    """Import the WSGI module afresh, as a server process starting up does."""
    module = sys.modules.get("fuel_planner.wsgi")
    return importlib.reload(module) if module else importlib.import_module("fuel_planner.wsgi")


def test_wsgi_application_loads() -> None:
    assert callable(start().application)


@override_settings(ROUTING_PROVIDER="ors", ORS_API_KEY="")
def test_server_refuses_to_start_without_routing_credentials() -> None:
    with pytest.raises(ImproperlyConfigured, match="ORS_API_KEY"):
        start()


@override_settings(ROUTING_PROVIDER="osrm", ORS_API_KEY="")
def test_server_starts_with_osrm_and_no_key() -> None:
    assert callable(start().application)


def test_startup_builds_the_station_index(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    load_reference_data(ReferenceFiles.in_directory(FIXTURES), strict=True)
    start()
    with django_assert_num_queries(0):
        assert station_index_source().get().station_count == 6


def test_startup_without_station_data_still_serves(capsys: pytest.CaptureFixture[str]) -> None:
    # Django reconfigures logging on startup, replacing pytest's log capture handler, so the
    # warning is read from the console handler's output.
    assert callable(start().application)
    assert "level=WARNING logger=fuel_planner.wsgi event=station_index_not_ready" in (
        capsys.readouterr().err
    )


def test_startup_loads_the_usa_outline() -> None:
    composition.usa_boundary.cache_clear()
    start()
    assert composition.usa_boundary.cache_info().currsize == 1
