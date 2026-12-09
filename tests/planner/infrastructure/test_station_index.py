import logging
import threading
import time
from decimal import Decimal
from unittest import mock

import pytest
from django.db import OperationalError
from pytest_django import DjangoAssertNumQueries

from planner.application.errors import ServiceNotReadyError
from planner.application.ports import StationDataset
from planner.domain.corridor import StationIndex
from planner.domain.models import Coordinate, Route, Station
from planner.infrastructure.data_loading.loader import ReferenceFiles, load_reference_data
from planner.infrastructure.models import Station as StationRecord
from planner.infrastructure.station_index import DatabaseStationIndexSource

pytestmark = pytest.mark.django_db


def test_no_stations_means_not_ready_and_nothing_is_cached(fixture_files: ReferenceFiles) -> None:
    source = DatabaseStationIndexSource()
    with pytest.raises(ServiceNotReadyError):
        source.get()
    load_reference_data(fixture_files, strict=True)
    assert source.get().station_count == 6


def test_database_errors_mean_not_ready_and_are_logged(caplog: pytest.LogCaptureFixture) -> None:
    source = DatabaseStationIndexSource()
    with (
        mock.patch.object(
            StationRecord.objects, "order_by", side_effect=OperationalError("no such table")
        ),
        caplog.at_level(logging.WARNING),
        pytest.raises(ServiceNotReadyError),
    ):
        source.get()
    assert "no such table" in caplog.text


def test_index_is_built_once_and_reused(
    fixture_files: ReferenceFiles, django_assert_num_queries: DjangoAssertNumQueries
) -> None:
    load_reference_data(fixture_files, strict=True)
    source = DatabaseStationIndexSource()
    first = source.get()
    with django_assert_num_queries(0):
        assert source.get() is first


def test_index_holds_domain_stations(fixture_files: ReferenceFiles) -> None:
    load_reference_data(fixture_files, strict=True)
    index = DatabaseStationIndexSource().get().index
    route = Route.from_points([[-90.30, 38.6358], [-90.20, 38.6358]])
    [candidate] = index.match(route, corridor_miles=1)
    assert candidate.station == Station(
        id=3,
        name="QT #3",
        address="I-70",
        city="St. Louis",
        state="MO",
        location=Coordinate(38.6301, -90.2001),
        price=Decimal("2.99912345"),
    )


def test_checksum_is_stable_and_changes_with_any_station_field(
    fixture_files: ReferenceFiles,
) -> None:
    load_reference_data(fixture_files, strict=True)
    checksum = DatabaseStationIndexSource().get().checksum
    assert len(checksum) == 16
    assert DatabaseStationIndexSource().get().checksum == checksum
    seen = {checksum}
    for change in (
        {"price": Decimal("2.99912346")},
        {"name": "QT #33"},
        {"address": "I-70 W"},
        {"city": "Saint Louis"},
        {"lat": 38.6359},
        {"lng": -90.2452},
    ):
        StationRecord.objects.filter(id=3).update(**change)
        changed = DatabaseStationIndexSource().get().checksum
        assert changed not in seen
        seen.add(changed)


def test_concurrent_first_requests_build_the_index_once() -> None:
    dataset = StationDataset(StationIndex([]), "0" * 16)
    builds = []

    def slow_build() -> StationDataset:
        builds.append(1)
        time.sleep(0.05)
        return dataset

    source = DatabaseStationIndexSource()
    results: list[StationDataset] = []
    with mock.patch("planner.infrastructure.station_index._build", slow_build):
        threads = [threading.Thread(target=lambda: results.append(source.get())) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    assert len(builds) == 1
    assert results == [dataset] * 8
