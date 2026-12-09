import pytest
from pytest_django import DjangoAssertNumQueries

from planner.domain.models import Coordinate, Place
from planner.infrastructure.data_loading.loader import ReferenceFiles, load_reference_data
from planner.infrastructure.places import DatabasePlaceLookup

pytestmark = pytest.mark.django_db


@pytest.fixture
def lookup(fixture_files: ReferenceFiles) -> DatabasePlaceLookup:
    load_reference_data(fixture_files, strict=True)
    return DatabasePlaceLookup()


ST_LOUIS = Place("St. Louis", "MO", Coordinate(38.6358, -90.2451))


@pytest.mark.parametrize(
    ("name", "state"),
    [
        ("St. Louis", "MO"),
        ("Saint Louis", "MO"),
        ("st louis", "mo"),
        ("  ST.   LOUIS ", " Mo "),
        ("St Louis City", "MO"),
    ],
)
def test_spellings_case_and_whitespace_resolve_to_one_place(
    lookup: DatabasePlaceLookup, name: str, state: str
) -> None:
    assert lookup.find(name, state) == ST_LOUIS


def test_the_largest_namesake_wins(lookup: DatabasePlaceLookup) -> None:
    springfield = lookup.find("Springfield", "IL")
    assert springfield is not None
    assert springfield.location == Coordinate(39.7911, -89.6446)


def test_exact_name_beats_the_name_without_its_place_type(lookup: DatabasePlaceLookup) -> None:
    assert lookup.find("New York City", "NY") == Place(
        "New York", "NY", Coordinate(40.6635, -73.9387)
    )
    assert lookup.find("Brooklyn", "NY") == Place("Brooklyn", "NY", Coordinate(40.65, -73.95))


def test_overrides_resolve_like_any_place(lookup: DatabasePlaceLookup) -> None:
    willow_beach = lookup.find("Willow Beach", "AZ")
    assert willow_beach == Place("Willow Beach", "AZ", Coordinate(35.87026, -114.65942))


@pytest.mark.parametrize(
    ("name", "state"),
    [
        ("Springfield", "MO"),
        ("Chicago", "ZZ"),
        ("Chicago", ""),
        ("", "IL"),
        ("...", "IL"),
        ("Atlantis", "IL"),
        ("Chicago", "il; drop table"),
    ],
)
def test_unknown_names_find_nothing(lookup: DatabasePlaceLookup, name: str, state: str) -> None:
    assert lookup.find(name, state) is None


def test_lookup_is_one_query(
    lookup: DatabasePlaceLookup, django_assert_num_queries: DjangoAssertNumQueries
) -> None:
    with django_assert_num_queries(1):
        lookup.find("New York City", "NY")
