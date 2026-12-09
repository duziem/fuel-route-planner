"""The committed reference data, loaded strictly once for this module."""

import csv
from collections.abc import Iterator
from pathlib import Path

import pytest
from django.conf import settings
from pytest_django import DjangoDbBlocker

from planner.domain.models import Coordinate
from planner.infrastructure.data_loading.loader import (
    LoadReport,
    ReferenceFiles,
    load_reference_data,
)
from planner.infrastructure.models import Place, Station
from planner.infrastructure.places import DatabasePlaceLookup
from planner.infrastructure.usa_boundary import load_boundary

EVERYDAY_CITIES = Path(__file__).resolve().parents[2] / "fixtures" / "everyday_cities.csv"
# Places sit at their town centre, so a few miles covers how the centre is drawn.
MAX_MILES_FROM_CITY_CENTRE = 5


@pytest.fixture(scope="module")
def report(django_db_setup: None, django_db_blocker: DjangoDbBlocker) -> Iterator[LoadReport]:
    with django_db_blocker.unblock():
        yield load_reference_data(ReferenceFiles.in_directory(settings.DATA_DIR), strict=True)
        Station.objects.all().delete()
        Place.objects.all().delete()


def test_strict_load_locates_every_us_station(report: LoadReport) -> None:
    assert report.rows_read == 8151
    assert report.rejected == []
    assert report.unmatched == []
    assert report.unresolved_namesakes == []
    assert report.stations_resolved_by_rack == 44
    assert report.station_overrides == 12
    assert report.outside_usa == {"canada": 620}
    assert report.duplicate_rows_merged == 905
    assert report.stations_stored == 6626
    assert sum(report.stations_by_source.values()) == 6626
    assert report.place_overrides == 12


@pytest.mark.django_db
def test_every_station_is_inside_the_usa_boundary(report: LoadReport) -> None:
    usa = load_boundary(settings.DATA_DIR / "us_boundary.geojson")
    outside = [
        (id_, city, state)
        for id_, city, state, lat, lng in Station.objects.values_list(
            "id", "city", "state", "lat", "lng"
        )
        if not usa.contains(Coordinate(lat, lng))
    ]
    assert outside == []


def _everyday_cities() -> list[tuple[str, str, float, float]]:
    with EVERYDAY_CITIES.open(newline="", encoding="utf-8") as handle:
        return [
            (row["typed"], row["state"], float(row["lat"]), float(row["lng"]))
            for row in csv.DictReader(handle)
        ]


@pytest.mark.django_db
@pytest.mark.parametrize(("typed", "state", "lat", "lng"), _everyday_cities())
def test_everyday_city_names_resolve_offline(
    report: LoadReport, typed: str, state: str, lat: float, lng: float
) -> None:
    place = DatabasePlaceLookup().find(typed, state)
    assert place is not None
    assert place.location.distance_miles(Coordinate(lat, lng)) < MAX_MILES_FROM_CITY_CENTRE


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("typed", "state", "lat", "lng"),
    [
        ("Mexico", "MO", 39.17, -91.88),
        ("Ontario", "CA", 34.06, -117.65),
        ("Canada", "KY", 37.61, -82.32),
        ("Shelby", "MI", 42.67, -83.03),  # the township of 74,000, not the village of 2,000
        ("Marlboro", "NJ", 40.32, -74.25),
    ],
)
def test_names_that_are_also_countries_or_shared_resolve_offline(
    report: LoadReport, typed: str, state: str, lat: float, lng: float
) -> None:
    place = DatabasePlaceLookup().find(typed, state)
    assert place is not None
    assert place.location.distance_miles(Coordinate(lat, lng)) < MAX_MILES_FROM_CITY_CENTRE


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("station_id", "lat", "lng"),
    [
        (7072, 36.06, -86.67),  # Antioch TN, I-24 exit 62: Nashville, not West Tennessee
        (72554, 30.80, -86.68),  # Baker FL, Okaloosa County
        (66863, 35.82, -88.60),  # Cedar Grove TN, I-40 exit 101
        (7078, 35.53, -89.00),  # Denmark TN, I-40 exit 68
        (70592, 34.17, -80.79),  # Elgin SC, I-20 exit 87
        (71259, 30.51, -88.23),  # Irvington AL, I-10 exit 10
        (2982, 32.99, -87.79),  # Knoxville AL, I-20/59 exit 52
        (72292, 30.02, -82.34),  # Lake Butler FL, the city on SR-121
        (65533, 41.56, -77.11),  # Liberty PA, US-15
        (52598, 40.20, -76.73),  # Middletown PA, I-76 exit 247
        (71646, 30.50, -84.46),  # Midway FL, I-10 exit 192, on a rack of its own
        (52602, 40.14, -77.55),  # Newburg PA, I-76 exit 226
        (2002, 46.72, -92.10),  # Superior WI, the city
        (60601, 46.72, -92.10),  # Superior WI, on a rack whose other stations are far away
        (61254, 36.02, -80.87),  # Union Grove NC, I-77 exit 65
        (982, 32.69, -114.62),  # Yuma AZ, the city on I-8, not its internal point
        (69907, 27.80, -97.40),  # Corpus Christi TX, the city on I-37
        (52644, 36.53, -77.54),  # Pleasant Hill NC, I-95 exit 180, not the Census namesake
        (72242, 39.36, -76.45),  # Nottingham MD, MD-7 and MD-43 in Baltimore County
        (65310, 40.52, -74.41),  # Edison NJ, Middlesex County
        (63349, 36.66, -87.44),  # Oak Grove KY, I-24 exit 86, by Fort Campbell
        (69740, 36.76, -81.86),  # Meadowview VA, I-81 exit 24
        (52638, 31.59, -102.89),  # Monahans TX, I-20 exit 80: the town, not annexed land
        (71468, 32.95, -99.80),  # Stamford TX, SR-6
        (69597, 39.90, -79.72),  # Uniontown PA, US-119, not Tharptown (Uniontown)
    ],
)
def test_stations_sit_at_the_town_their_highway_passes(
    report: LoadReport, station_id: int, lat: float, lng: float
) -> None:
    station = Station.objects.get(id=station_id)
    distance = Coordinate(station.lat, station.lng).distance_miles(Coordinate(lat, lng))
    assert distance < MAX_MILES_FROM_CITY_CENTRE
