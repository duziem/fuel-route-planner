from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest import mock

import pytest

from planner.infrastructure.data_loading.files import ReferenceDataError
from planner.infrastructure.data_loading.loader import (
    LoadRefusedError,
    ReferenceFiles,
    load_reference_data,
)
from planner.infrastructure.models import Place, Station
from tests.planner.infrastructure.conftest import FUEL_HEADER, FuelCsv

pytestmark = pytest.mark.django_db


def stations() -> dict[int, tuple[object, ...]]:
    fields = ("name", "address", "city", "state", "lat", "lng", "price", "geocode_source")
    return {row[0]: row[1:] for row in Station.objects.values_list("id", *fields)}


def test_strict_load_of_the_fixture(fixture_files: ReferenceFiles) -> None:
    report = load_reference_data(fixture_files, strict=True)

    assert report.rows_read == 9
    assert report.rejected == []
    assert report.outside_usa == {"canada": 1}
    assert report.duplicate_rows_merged == 2
    assert report.stations_by_source == {"census": 3, "geonames": 1, "manual": 2}
    assert report.station_overrides == 1
    assert report.unmatched == []
    assert report.stations_resolved_by_rack == 1
    assert report.unresolved_namesakes == []
    assert report.stations_stored == 6
    assert report.places_stored == 8
    assert report.place_namesakes_dropped == 1
    assert report.elapsed_seconds >= 0
    assert stations() == {
        1: (
            "PILOT #1",
            "I-90, EXIT 1",
            "Chicago",
            "IL",
            41.837,
            -87.6847,
            Decimal("3.459"),
            "census",
        ),
        2: ("LOVES #2", "I-55", "Springfield", "IL", 39.7911, -89.6446, Decimal("3.05"), "census"),
        3: ("QT #3", "I-70", "St. Louis", "MO", 38.6301, -90.2001, Decimal("2.99912345"), "manual"),
        4: ("TA", "I-65", "Hamlet", "IN", 41.38, -86.6, Decimal("3.3"), "geonames"),
        5: (
            "PILOT",
            "US-93",
            "Willow Beach",
            "AZ",
            35.87026,
            -114.65942,
            Decimal("3.899"),
            "manual",
        ),
        6: ("SUNOCO", "I-278", "New York City", "NY", 40.6635, -73.9387, Decimal("4.5"), "census"),
    }


def test_places_keep_the_highest_ranked_namesake_and_the_overrides(
    fixture_files: ReferenceFiles,
) -> None:
    load_reference_data(fixture_files, strict=True)
    springfield = Place.objects.get(name_key="springfield", state="IL")
    assert (springfield.lat, springfield.rank) == (39.7911, 170_000_000)
    override = Place.objects.get(name_key="willowbeach", state="AZ")
    assert (override.display_name, override.source) == ("Willow Beach", "manual")
    assert Place.objects.get(name_key="lynchburgmoorecounty").display_name == (
        "Lynchburg, Moore County"
    )


def test_reload_is_idempotent(fixture_files: ReferenceFiles) -> None:
    first = load_reference_data(fixture_files, strict=True)
    before = (stations(), list(Place.objects.values_list("name_key", "state", "lat", "lng")))
    second = load_reference_data(fixture_files, strict=True)
    after = (stations(), list(Place.objects.values_list("name_key", "state", "lat", "lng")))
    assert sorted(before[1]) == sorted(after[1])
    assert before[0] == after[0]
    assert (first.stations_stored, first.places_stored) == (
        second.stations_stored,
        second.places_stored,
    )


def test_a_failed_write_rolls_back_to_the_previous_data(
    fixture_files: ReferenceFiles, fuel_csv: FuelCsv
) -> None:
    load_reference_data(fixture_files, strict=True)
    before = stations()
    with (
        mock.patch.object(Station.objects, "bulk_create", side_effect=RuntimeError("disk full")),
        pytest.raises(RuntimeError, match="disk full"),
    ):
        load_reference_data(fuel_csv("9,NEW,I-1,Chicago,IL,1,3"), strict=True)
    assert stations() == before
    assert Place.objects.count() == 8


def test_strict_mode_refuses_unmatched_stations_and_writes_nothing(
    fixture_files: ReferenceFiles, fuel_csv: FuelCsv
) -> None:
    load_reference_data(fixture_files, strict=True)
    before = stations()
    files = fuel_csv("1,A,I-1,Chicago,IL,1,3", "2,B,I-2,Atlantis,IL,1,3", "3,C,I-3,Gary,IN,1,3")
    with pytest.raises(LoadRefusedError) as error:
        load_reference_data(files, strict=True)
    assert error.value.report.unmatched == [(2, "Atlantis", "IL"), (3, "Gary", "IN")]
    assert "2 stations have no known location" in str(error.value)
    assert stations() == before


def test_lenient_mode_skips_unmatched_stations(fuel_csv: FuelCsv) -> None:
    files = fuel_csv("1,A,I-1,Chicago,IL,1,3", "2,B,I-2,Atlantis,IL,1,3")
    report = load_reference_data(files, strict=False)
    assert report.unmatched == [(2, "Atlantis", "IL")]
    assert set(stations()) == {1}


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        ("1,A,I-1,Chicago,IL,1,abc", "invalid price"),
        ("1,A,I-1,Chicago,IL,1,", "invalid price"),
        ("1,A,I-1,Chicago,IL,1,0", "invalid price"),
        ("1,A,I-1,Chicago,IL,1,-1", "invalid price"),
        ("1,A,I-1,Chicago,IL,1,20.01", "invalid price"),
        ("1,A,I-1,Chicago,IL,1,NaN", "invalid price"),
        ("1,A,I-1,Chicago,IL,1,Infinity", "invalid price"),
        ("1,A,I-1,Chicago,IL,1,1e1", "invalid price"),
        ("1,A,I-1,Chicago,IL,1,3.123456789", "invalid price"),
        ("x,A,I-1,Chicago,IL,1,3", "invalid id"),
        ("-5,A,I-1,Chicago,IL,1,3", "invalid id"),
        ("1_000,A,I-1,Chicago,IL,1,3", "invalid id"),
        ("0,A,I-1,Chicago,IL,1,3", "invalid id"),
        ("2147483648,A,I-1,Chicago,IL,1,3", "invalid id"),
        (",A,I-1,Chicago,IL,1,3", "invalid id"),
        ("1,A,I-1,Chicago,XX,1,3", "unknown state"),
        ("1,A,I-1,Chicago,,1,3", "unknown state"),
        ("1, ,I-1,Chicago,IL,1,3", "missing name"),
        ("1,A,I-1, ,IL,1,3", "missing city"),
        ("1,A,I-1,Chicago,IL", "wrong number of columns"),
        ("1,A\x00B,I-1,Chicago,IL,1,3", "control character"),
        ("1,A,I-1\x07,Chicago,IL,1,3", "control character"),
        ("1,A,I-1,Chicago,IL,1,3,extra", "wrong number of columns"),
        (f"1,{'A' * 256},I-1,Chicago,IL,1,3", "value too long"),
    ],
)
def test_invalid_rows_are_rejected_and_fail_strict_mode(
    fuel_csv: FuelCsv, row: str, reason: str
) -> None:
    files = fuel_csv(row, "7,GOOD,I-1,Chicago,IL,1,3")
    report = load_reference_data(files, strict=False)
    assert [(rejection.line, rejection.reason) for rejection in report.rejected] == [(2, reason)]
    assert set(stations()) == {7}
    with pytest.raises(LoadRefusedError, match="1 rows were rejected"):
        load_reference_data(files, strict=True)


@pytest.mark.parametrize("price", ["20", "0.01", "3.12345678", " 3.5 "])
def test_prices_inside_the_accepted_range(fuel_csv: FuelCsv, price: str) -> None:
    load_reference_data(fuel_csv(f"1,A,I-1,Chicago,IL,1,{price}"), strict=True)
    assert Station.objects.get().price == Decimal(price.strip())


def test_rows_outside_the_fifty_states_and_dc_are_counted_by_region(fuel_csv: FuelCsv) -> None:
    files = fuel_csv(
        "1,A,I-1,Toronto,ON,1,3",
        "2,B,I-1,Montreal,qc,1,3",
        "3,C,PR-52,San Juan,PR,1,3",
        "4,D,I-1,Chicago,il,1,3",
    )
    report = load_reference_data(files, strict=True)
    assert report.outside_usa == {"canada": 2, "territory": 1}
    assert stations()[4][3] == "IL"


def test_duplicates_keep_the_lowest_price_and_most_common_name(fuel_csv: FuelCsv) -> None:
    files = fuel_csv(
        "1,PILOT #1,I-1,Chicago,IL,1,3.50",
        "1,PILOT TRAVEL CENTER #1,I-1,Chicago,IL,2,3.40",
        "1,PILOT #1,I-1,Chicago,IL,1,3.60",
        "2,AB,I-1,Chicago,IL,1,3",
        "2,ABC,I-1,Chicago,IL,1,3",
        "3,BB,I-1,Chicago,IL,1,3",
        "3,AA,I-1,Chicago,IL,1,3",
    )
    report = load_reference_data(files, strict=True)
    assert report.duplicate_rows_merged == 4
    rows = stations()
    assert rows[1][0] == "PILOT #1"
    assert rows[1][6] == Decimal("3.40")
    assert rows[2][0] == "ABC"
    assert rows[3][0] == "AA"


def test_duplicates_that_disagree_on_location_are_rejected(fuel_csv: FuelCsv) -> None:
    files = fuel_csv(
        "1,A,I-1,Chicago,IL,1,3",
        "1,A,I-1,Springfield,IL,1,3",
        "2,B,I-1,Chicago,IL,1,3",
    )
    report = load_reference_data(files, strict=False)
    assert [(r.line, r.reason) for r in report.rejected] == [
        (2, "duplicate id with a different location"),
        (3, "duplicate id with a different location"),
    ]
    assert set(stations()) == {2}


def test_text_whitespace_is_collapsed_and_case_is_kept(fuel_csv: FuelCsv) -> None:
    load_reference_data(fuel_csv('1,  Pilot   #1 ," I-1,  EXIT 2 ", chicago ,IL,1,3'), strict=True)
    assert stations()[1][:3] == ("Pilot #1", "I-1, EXIT 2", "chicago")


@pytest.mark.parametrize("strict", [True, False])
def test_an_empty_price_list_never_replaces_the_stored_stations(
    fixture_files: ReferenceFiles, fuel_csv: FuelCsv, strict: bool
) -> None:
    load_reference_data(fixture_files, strict=True)
    with pytest.raises(LoadRefusedError, match="no stations"):
        load_reference_data(fuel_csv("1,A,I-1,Atlantis,IL,1,3"), strict=strict)
    assert len(stations()) == 6


# Two Midways: the larger one in the west, the one the stations mean near Tallahassee.
NAMESAKES = (
    "name,state,lat,lng,rank,source\n"
    "Midway,FL,30.41,-87.01,5000,census\n"
    "Midway,FL,30.50,-84.46,3000,census\n"
    "Tallahassee,FL,30.44,-84.28,200000,census\n"
    "Lake City,FL,30.19,-82.64,12000,census\n"
    "Chipley,FL,30.78,-85.54,3600,census\n"
    "Biloxi,MS,30.40,-89.50,49000,census\n"
)


@pytest.fixture
def namesakes(tmp_path: Path, fuel_csv: FuelCsv) -> Callable[..., ReferenceFiles]:
    places = tmp_path / "namesakes.csv"
    places.write_text(NAMESAKES, encoding="utf-8")

    def files(*rows: str) -> ReferenceFiles:
        base = fuel_csv(*rows)
        return replace(base, places=places)

    return files


def test_a_shared_name_resolves_to_the_namesake_near_its_racks_other_stations(
    namesakes: Callable[..., ReferenceFiles],
) -> None:
    files = namesakes(
        "1,A,I-10,Tallahassee,FL,20,3",
        "2,B,I-10,Lake City,FL,20,3",
        "3,C,I-10 EXIT 192,Midway,FL,20,3",
        # On a rack with no other stations: pooled with the other Midway station's rack.
        "4,D,I-10 EXIT 192,Midway,FL,155,3",
    )
    report = load_reference_data(files, strict=True)
    assert report.stations_resolved_by_rack == 2
    assert stations()[3][4:6] == (30.50, -84.46)
    assert stations()[4][4:6] == (30.50, -84.46)


def test_a_shared_name_without_stations_to_compare_is_unresolved(
    namesakes: Callable[..., ReferenceFiles],
) -> None:
    files = namesakes("1,A,I-10,Tallahassee,FL,20,3", "3,C,I-10,Midway,FL,30,3")
    with pytest.raises(LoadRefusedError, match="1 stations are at a place name"):
        load_reference_data(files, strict=True)
    report = load_reference_data(files, strict=False)
    assert report.unresolved_namesakes == [(3, "Midway", "FL")]
    assert stations()[3][4:6] == (30.41, -87.01)


def test_a_few_distant_rack_neighbours_do_not_sway_the_choice(
    namesakes: Callable[..., ReferenceFiles],
) -> None:
    files = namesakes(
        "1,A,I-10,Tallahassee,FL,20,3",
        "2,B,I-10,Tallahassee,FL,20,3",
        "3,C,I-10,Tallahassee,FL,20,3",
        "4,D,I-10,Biloxi,MS,20,3",
        "5,E,I-10,Biloxi,MS,20,3",
        "6,F,I-10 EXIT 192,Midway,FL,20,3",
    )
    load_reference_data(files, strict=True)
    assert stations()[6][4:6] == (30.50, -84.46)


def test_a_namesake_not_clearly_nearest_the_racks_is_unresolved(
    namesakes: Callable[..., ReferenceFiles],
) -> None:
    # Chipley lies between the two Midways, a little nearer the eastern one.
    files = namesakes("1,A,I-10,Chipley,FL,20,3", "2,B,I-10,Midway,FL,20,3")
    with pytest.raises(LoadRefusedError, match="1 stations are at a place name"):
        load_reference_data(files, strict=True)
    report = load_reference_data(files, strict=False)
    assert report.stations_resolved_by_rack == 0
    assert report.unresolved_namesakes == [(2, "Midway", "FL")]
    assert stations()[2][4:6] == (30.41, -87.01)


def test_a_station_override_places_a_station_whatever_its_city(
    namesakes: Callable[..., ReferenceFiles], tmp_path: Path
) -> None:
    path = tmp_path / "verified_stations.csv"
    path.write_text(
        "id,lat,lng,source_note\n2,30.51,-84.47,Midway exit 192\n3,30.1,-84.1,Atlantis\n",
        encoding="utf-8",
    )
    files = replace(
        namesakes("1,A,I-10,Chipley,FL,20,3", "2,B,I-10,Midway,FL,20,3", "3,C,I-1,Atlantis,FL,,3"),
        station_overrides=path,
    )
    report = load_reference_data(files, strict=True)
    assert (report.unresolved_namesakes, report.unmatched) == ([], [])
    assert report.station_overrides == 2
    assert stations()[2][4:] == (30.51, -84.47, Decimal(3), "manual")
    assert stations()[3][4:6] == (30.1, -84.1)


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        (["99,41,-87,note"], "line 2: station 99 is not a US station in the price list"),
        (["7,51,-114,note"], "line 2: station 7 is not a US station in the price list"),
        (["1,41,-87,"], "line 2: missing source note"),
        (["1,41,-87,a", "1,41,-87,b"], "line 3: duplicate override"),
        (["x,41,-87,a"], "line 2: invalid number"),
        (["1,95,-87,a"], "line 2: lat must be between -90 and 90"),
        (["1,41,-87"], "line 2: wrong number of columns"),
    ],
)
def test_invalid_station_overrides_are_errors(
    tmp_path: Path, fixture_files: ReferenceFiles, rows: list[str], message: str
) -> None:
    path = tmp_path / "station_overrides.csv"
    path.write_text("id,lat,lng,source_note\n" + "\n".join(rows) + "\n", encoding="utf-8")
    with pytest.raises(ReferenceDataError, match=message):
        load_reference_data(replace(fixture_files, station_overrides=path), strict=False)


def test_a_field_too_large_to_parse_is_an_error(
    tmp_path: Path, fixture_files: ReferenceFiles
) -> None:
    path = tmp_path / "fuel.csv"
    path.write_text(FUEL_HEADER + '1,"' + "A" * 200_000 + '",I-1,Chicago,IL,1,3\n')
    with pytest.raises(ReferenceDataError, match=r"fuel\.csv line 2: field larger than"):
        load_reference_data(replace(fixture_files, fuel_prices=path), strict=False)


def test_a_blank_rack_has_no_neighbours(namesakes: Callable[..., ReferenceFiles]) -> None:
    files = namesakes("1,A,I-10,Tallahassee,FL,,3", "3,C,I-10,Midway,FL,,3")
    report = load_reference_data(files, strict=False)
    assert report.unresolved_namesakes == [(3, "Midway", "FL")]


@pytest.mark.parametrize(
    ("header", "message"),
    [
        ("OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID\n", "Retail Price"),
        ("OPIS Truckstop ID,Truckstop Name,Address,City,State,Retail Price\n", "Rack ID"),
        ("", "Retail Price"),
    ],
)
def test_a_price_list_without_the_expected_columns_is_an_error(
    fuel_csv: FuelCsv, header: str, message: str
) -> None:
    with pytest.raises(ReferenceDataError, match=message):
        load_reference_data(fuel_csv(header=header), strict=False)


def test_padded_headers_are_accepted(fuel_csv: FuelCsv) -> None:
    header = " OPIS Truckstop ID , Truckstop Name,Address,City,State,Rack ID,Retail Price \n"
    load_reference_data(fuel_csv("1,A,I-1,Chicago,IL,1,3", header=header), strict=True)
    assert set(stations()) == {1}


def test_a_price_list_that_is_not_utf8_is_an_error(
    tmp_path: Path, fixture_files: ReferenceFiles
) -> None:
    path = tmp_path / "fuel.csv"
    path.write_bytes(b"OPIS Truckstop ID,Truckstop Name\n1,\xff\n")
    files = replace(fixture_files, fuel_prices=path)
    with pytest.raises(ReferenceDataError, match="not valid UTF-8"):
        load_reference_data(files, strict=False)


def test_a_missing_file_is_an_error(tmp_path: Path, fixture_files: ReferenceFiles) -> None:
    files = replace(fixture_files, places=tmp_path / "nope.csv")
    with pytest.raises(ReferenceDataError, match=r"nope\.csv"):
        load_reference_data(files, strict=False)


@pytest.mark.parametrize(
    ("row", "message"),
    [
        ("Chicago,IL,91,-87,1,census", "line 2: lat must be between -90 and 90"),
        ("Chicago,IL,abc,-87,1,census", "line 2: invalid number"),
        ("Chicago,IL,41,-87,x,census", "line 2: invalid number"),
        ("Chicago,PR,41,-87,1,census", "line 2: unknown state 'PR'"),
        ("Chicago,IL,41,-87,1,osm", "line 2: unknown source 'osm'"),
        ("...,IL,41,-87,1,census", "line 2: name has no letters or digits"),
        ("Chicago,IL,41,-87,1", "line 2: wrong number of columns"),
    ],
)
def test_invalid_places_files_are_errors(
    tmp_path: Path, fixture_files: ReferenceFiles, row: str, message: str
) -> None:
    path = tmp_path / "places.csv"
    path.write_text(f"name,state,lat,lng,rank,source\n{row}\n", encoding="utf-8")
    files = replace(fixture_files, places=path)
    with pytest.raises(ReferenceDataError, match=message):
        load_reference_data(files, strict=False)


def test_places_file_needs_its_columns(tmp_path: Path, fixture_files: ReferenceFiles) -> None:
    path = tmp_path / "places.csv"
    path.write_text("name,state,lat\n", encoding="utf-8")
    files = replace(fixture_files, places=path)
    with pytest.raises(ReferenceDataError, match="lng, rank, source"):
        load_reference_data(files, strict=False)


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        (["Chicago,IL,41,-87,note"], "line 2: 'Chicago, IL' is already a known place"),
        (["St Louis,MO,41,-87,note"], "line 2: 'St Louis, MO' is already a known place"),
        (["Atlantis,IL,41,-87,"], "line 2: missing source note"),
        (["Atlantis,IL,41,-87,a", "ATLANTIS,il,41,-87,b"], "line 3: duplicate override"),
        (["Atlantis,IL,41,-200,a"], "line 2: lng must be between -180 and 180"),
    ],
)
def test_invalid_overrides_are_errors(
    tmp_path: Path, fixture_files: ReferenceFiles, rows: list[str], message: str
) -> None:
    path = tmp_path / "overrides.csv"
    path.write_text("city,state,lat,lng,source_note\n" + "\n".join(rows) + "\n", encoding="utf-8")
    files = replace(fixture_files, place_overrides=path)
    with pytest.raises(ReferenceDataError, match=message):
        load_reference_data(files, strict=False)
