import csv
import io
import json
import math
import struct
import zipfile
from pathlib import Path

import pytest

from scripts import build_places as bp

CENSUS_HEADER = (
    "USPS|GEOID|GEOIDFQ|ANSICODE|NAME|LSAD|FUNCSTAT|ALAND|AWATER|ALAND_SQMI|AWATER_SQMI|"
    "INTPTLAT|INTPTLONG                                                                      "
)


def census_line(state: str, name: str, lsad: str, aland: int, point: tuple[float, float]) -> str:
    return f"{state}|0|0|0|{name}|{lsad}|A|{aland}|0|0|0|{point[0]}|{point[1]}"


def geonames_line(  # noqa: PLR0913 - mirrors the columns of the dump
    geoname_id: int, name: str, state: str, population: int, *, code: str = "PPL", klass: str = "P"
) -> str:
    fields = [str(geoname_id), name, name, "", "40.5", "-80.25", klass, code, "US", "", state]
    fields += ["", "", "", str(population), "", "200", "America/New_York", "2024-01-01"]
    return "\t".join(fields)


@pytest.mark.parametrize(
    ("name", "lsad", "state", "expected"),
    [
        ("Abbeville city", "25", "AL", ["Abbeville"]),
        ("Abanda CDP", "57", "AL", ["Abanda"]),
        ("Vienna town", "43", "VA", ["Vienna"]),
        ("Skokie village", "47", "IL", ["Skokie"]),
        ("Naugatuck borough", "21", "CT", ["Naugatuck"]),
        ("Anchorage municipality", "37", "AK", ["Anchorage"]),
        ("Juneau city and borough", "53", "AK", ["Juneau"]),
        ("Ranson corporation", "CN", "WV", ["Ranson"]),
        ("Winston-Salem city", "25", "NC", ["Winston-Salem"]),
        ("Jersey City city", "25", "NJ", ["Jersey City"]),
        ("Milford city (balance)", "00", "CT", ["Milford"]),
        ("Indianapolis city (balance)", "00", "IN", ["Indianapolis"]),
        ("Carson City", "00", "NV", ["Carson City"]),
        (
            "Nashville-Davidson metropolitan government (balance)",
            "00",
            "TN",
            ["Nashville-Davidson", "Nashville"],
        ),
        (
            "Louisville/Jefferson County metro government (balance)",
            "00",
            "KY",
            ["Louisville/Jefferson County", "Louisville"],
        ),
        ("Lexington-Fayette urban county", "UC", "KY", ["Lexington-Fayette", "Lexington"]),
        (
            "Athens-Clarke County unified government (balance)",
            "00",
            "GA",
            ["Athens-Clarke County", "Athens"],
        ),
        (
            "Augusta-Richmond County consolidated government (balance)",
            "00",
            "GA",
            ["Augusta-Richmond County", "Augusta"],
        ),
        (
            "Lynchburg, Moore County metropolitan government",
            "MG",
            "TN",
            ["Lynchburg, Moore County", "Lynchburg"],
        ),
        ("Echols County consolidated government", "CG", "GA", ["Echols County"]),
        ("Macon-Bibb County", "00", "GA", ["Macon-Bibb County", "Macon"]),
        ("Butte-Silver Bow (balance)", "00", "MT", ["Butte-Silver Bow", "Butte"]),
        ("Urban Honolulu CDP", "57", "HI", ["Urban Honolulu", "Honolulu"]),
        ("Boise City city", "25", "ID", ["Boise City", "Boise"]),
        ("Boise City city", "25", "OK", ["Boise City"]),
        ("Bath (Berkeley Springs) town", "43", "WV", ["Bath", "Berkeley Springs"]),
        ("San Buenaventura (Ventura) city", "25", "CA", ["San Buenaventura", "Ventura"]),
    ],
)
def test_census_names_strip_the_place_type_and_add_aliases(
    name: str, lsad: str, state: str, expected: list[str]
) -> None:
    assert bp.census_names(name, lsad, state) == expected


def test_read_census_keeps_states_and_dc_and_tolerates_padded_headers() -> None:
    lines = [
        CENSUS_HEADER,
        census_line("IL", "Chicago city", "25", 589_000_000, (41.837, -87.6847)),
        census_line("DC", "Washington city", "25", 158_000_000, (38.904, -77.0163)),
        census_line("PR", "San Juan zona urbana", "62", 100, (18.4, -66.06)),
        census_line(
            "TN", "Nashville-Davidson metropolitan government (balance)", "00", 5, (36, -86)
        ),
    ]
    rows = bp.read_census(lines)
    assert [(r.name, r.state, r.source) for r in rows] == [
        ("Chicago", "IL", "census"),
        ("Washington", "DC", "census"),
        ("Nashville-Davidson", "TN", "census"),
        ("Nashville", "TN", "census"),
    ]
    assert rows[0] == bp.PlaceRow("Chicago", "IL", 41.837, -87.6847, 0, "census", 589_000_000)


def test_read_census_rejects_an_unexpected_layout() -> None:
    with pytest.raises(ValueError, match="INTPTLAT"):
        bp.read_census(["USPS|NAME|LSAD|ALAND"])


def test_station_cities_missing_from_census_are_needed_with_every_lookup_key() -> None:
    fuel = [
        "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price",
        "1,A,I-80,Chicago,IL,1,3.1",
        "2,B,I-80,Hamlet Town,IN,1,3.1",
        "3,C,I-80,Toronto,ON,1,3.1",
        "4,D,I-80,St. Joe,MO,1,3.1",
    ]
    known = {("chicago", "IL"), ("saintjoseph", "MO")}
    assert bp.needed_station_keys(fuel, known) == {
        ("hamlettown", "IN"),
        ("hamlet", "IN"),
        ("saintjoe", "MO"),
    }


def test_station_city_found_through_its_shorter_key_is_not_needed() -> None:
    fuel = ["OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price"]
    fuel.append("1,A,I-80,Jim Thorpe Borough,PA,1,3.1")
    assert bp.needed_station_keys(fuel, {("jimthorpe", "PA")}) == set()


def test_geonames_keeps_every_current_us_populated_place_by_name() -> None:
    lines = [
        geonames_line(1, "Brooklyn", "NY", 2_736_074, code="PPLA2"),
        geonames_line(2, "Tiny Hamlet", "IN", 0),
        geonames_line(5, "Old Town", "NY", 5_000, code="PPLH"),
        geonames_line(6, "Gone", "NY", 5_000, code="PPLQ"),
        geonames_line(7, "Ruins", "NY", 5_000, code="PPLW"),
        geonames_line(8, "Mount Rainier", "WA", 5_000, code="MT", klass="T"),
        geonames_line(9, "San Juan", "PR", 300_000),
        geonames_line(12, "Midway", "FL", 3_000),
        geonames_line(10, "Midway", "FL", 1_200),
        geonames_line(11, "Midway", "FL", 3_000),
        geonames_line(13, "...", "FL", 3_000),
    ]
    places = bp.read_geonames(lines)
    assert {
        key: [(r.name, r.rank, r.source, r.feature) for r in rows] for key, rows in places.items()
    } == {
        ("brooklyn", "NY"): [("Brooklyn", 2_736_074, "geonames", "PPLA2")],
        ("tinyhamlet", "IN"): [("Tiny Hamlet", 0, "geonames", "PPL")],
        ("midway", "FL"): [
            ("Midway", 3_000, "geonames", "PPL"),
            ("Midway", 3_000, "geonames", "PPL"),
            ("Midway", 1_200, "geonames", "PPL"),
        ],
    }


def test_geonames_namesakes_are_ordered_by_population_then_lowest_id() -> None:
    lines = [geonames_line(12, "Midway", "FL", 3_000), geonames_line(11, "Midway", "FL", 3_000)]
    lines[1] = lines[1].replace("40.5", "41.5", 1)
    assert [r.lat for r in bp.read_geonames(lines)[("midway", "FL")]] == [41.5, 40.5]


def row(  # noqa: PLR0913 - the fields of a place row
    name: str, state: str, lat: float, rank: int = 0, *, source: str = "census", area: int = 0
) -> bp.PlaceRow:
    return bp.PlaceRow(name, state, lat, -80.0, rank, source, area)


def gn(name: str, state: str, lat: float, population: int, feature: str = "PPL") -> bp.PlaceRow:
    return bp.PlaceRow(name, state, lat, -80.0, population, "geonames", feature=feature)


def area_m2(radius_miles: float) -> int:
    """Land area of a circular place with the given radius."""
    return round(math.pi * (radius_miles * 1609.344) ** 2)


def on_land(lat: float, lng: float) -> bool:
    return lat < 50  # everything north of the 50th parallel is "water" in these tests


def test_census_places_take_the_town_centre_and_population_of_their_geonames_namesake() -> None:
    # 0.1 degrees of latitude is ~6.9 miles; 1 degree ~69 miles.
    census = [
        row("Yuma", "AZ", 32.5, area=area_m2(6.2)),
        row("Hamlet", "IN", 41.0, area=area_m2(1)),
        row("Far", "OH", 40.0, area=area_m2(1)),
    ]
    geonames = {
        ("yuma", "AZ"): [gn("Yuma", "AZ", 32.7, 93_000), gn("Yuma", "AZ", 36.0, 500)],
        ("hamlet", "IN"): [gn("Hamlet", "IN", 41.01, 800)],
        ("far", "OH"): [gn("Far", "OH", 41.0, 500)],
    }
    selection = bp.select_places(census, geonames, set(), on_land)
    assert selection.rows == [
        row("Yuma", "AZ", 32.7, 93_000, area=area_m2(6.2)),
        row("Hamlet", "IN", 41.0, 800, area=area_m2(1)),
        row("Far", "OH", 40.0, 0, area=area_m2(1)),
    ]
    assert selection.repointed == 1


def test_the_town_centre_is_the_most_populous_namesake_nearby_not_the_nearest() -> None:
    census = [row("Lenexa", "KS", 39.0, area=area_m2(3.5))]
    geonames = {
        ("lenexa", "KS"): [gn("Lenexa", "KS", 39.1, 57_000), gn("Lenexa", "KS", 39.01, 0)],
    }
    selection = bp.select_places(census, geonames, set(), on_land)
    assert selection.rows == [row("Lenexa", "KS", 39.1, 57_000, area=area_m2(3.5))]


def test_a_neighbourhood_of_another_city_is_not_a_town_centre() -> None:
    census = [row("Kensington", "NY", 40.79, area=area_m2(0.5))]
    geonames = {
        ("kensington", "NY"): [
            gn("Kensington", "NY", 40.65, 39_120, feature="PPLX"),
            gn("Kensington", "NY", 40.7934, 1_185),
        ],
    }
    selection = bp.select_places(census, geonames, set(), on_land)
    assert selection.rows == [row("Kensington", "NY", 40.7934, 1_185, area=area_m2(0.5))]


def test_a_town_centre_implausibly_far_for_the_places_size_keeps_the_census_point() -> None:
    # Sunrise, FL covers ~18 square miles; a namesake ~9.7 miles away is a misplaced point.
    census = [row("Sunrise", "FL", 26.0, area=area_m2(2.3))]
    geonames = {("sunrise", "FL"): [gn("Sunrise", "FL", 26.14, 84_439)]}
    selection = bp.select_places(census, geonames, set(), on_land)
    assert selection.rows == [row("Sunrise", "FL", 26.0, 84_439, area=area_m2(2.3))]
    assert selection.repointed == 0


def test_a_county_seat_is_the_town_centre_however_far_from_the_internal_point() -> None:
    # Monahans, TX: annexed land puts the internal point 12 mi from the town on I-20.
    census = [row("Monahans", "TX", 31.42, area=area_m2(3))]
    geonames = {("monahans", "TX"): [gn("Monahans", "TX", 31.594, 7_690, feature="PPLA2")]}
    selection = bp.select_places(census, geonames, set(), on_land)
    assert selection.rows == [row("Monahans", "TX", 31.594, 7_690, area=area_m2(3))]


def test_a_small_place_may_still_move_a_mile_to_its_town_centre() -> None:
    census = [row("Tiny", "OH", 40.0, area=area_m2(0.1))]
    geonames = {("tiny", "OH"): [gn("Tiny", "OH", 40.014, 1_500)]}
    selection = bp.select_places(census, geonames, set(), on_land)
    assert selection.rows == [row("Tiny", "OH", 40.014, 1_500, area=area_m2(0.1))]


def test_namesakes_close_enough_to_be_one_town_are_kept_once() -> None:
    census = [
        row("Superior", "WI", 46.72, 26_579, area=area_m2(5)),
        row("Superior", "WI", 46.75, area=area_m2(1)),
        row("Union", "WI", 44.0, area=area_m2(1)),
        row("Union", "WI", 45.0, area=area_m2(1)),
    ]
    geonames = {
        ("antioch", "TN"): [
            gn("Antioch", "TN", 36.0, 0),
            gn("Antioch", "TN", 36.05, 0),
            gn("Antioch", "TN", 35.5, 0),
        ],
    }
    selection = bp.select_places(census, geonames, {("antioch", "TN")}, on_land)
    assert selection.rows == [
        census[0],
        census[2],
        census[3],
        gn("Antioch", "TN", 36.0, 0),
        gn("Antioch", "TN", 35.5, 0),
    ]


def test_selection_adds_larger_or_needed_geonames_places_missing_from_census() -> None:
    census = [row("Chicago", "IL", 41.8)]
    geonames = {
        ("chicago", "IL"): [gn("Chicago", "IL", 45.0, 10)],
        ("brooklyn", "NY"): [gn("Brooklyn", "NY", 40.6, 2_736_074), gn("Brooklyn", "NY", 42, 9)],
        ("smallplace", "IN"): [gn("Small Place", "IN", 41.0, 999)],
        ("antioch", "TN"): [gn("Antioch", "TN", 36.0, 0), gn("Antioch", "TN", 35.5, 0)],
        ("islet", "ME"): [gn("Islet", "ME", 55.0, 5_000)],
    }
    selection = bp.select_places(census, geonames, {("antioch", "TN")}, on_land)
    assert selection.rows == [
        census[0],
        gn("Brooklyn", "NY", 40.6, 2_736_074),
        gn("Antioch", "TN", 36.0, 0),
        gn("Antioch", "TN", 35.5, 0),
    ]
    assert selection.dropped == [gn("Islet", "ME", 55.0, 5_000)]
    assert selection.relocated == []


def test_a_larger_town_far_from_a_census_namesake_is_added_beside_it() -> None:
    census = [row("Shelby", "MI", 43.6, area=area_m2(1))]  # takes its town's 5,000 people
    geonames = {
        ("shelby", "MI"): [
            gn("Shelby", "MI", 42.67, 74_099),
            gn("Shelby", "MI", 43.3, 5_000),  # ~21 mi: the Census place's own town
            gn("Shelby", "MI", 41.0, 900),  # too small to add
            gn("Shelby", "MI", 42.0, 9_000),  # not clearly larger than the Census place
            gn("Shelby", "MI", 40.0, 60_000, feature="PPLX"),  # a section of another city
        ],
    }
    selection = bp.select_places(census, geonames, set(), on_land)
    assert selection.rows == [
        row("Shelby", "MI", 43.6, 5_000, area=area_m2(1)),
        gn("Shelby", "MI", 42.67, 74_099),
    ]


def test_census_points_off_land_move_to_the_nearest_namesake_on_land_or_are_dropped() -> None:
    census = [
        row("San Francisco", "CA", 50.3, area=120),
        row("Portland", "ME", 60.0, area=55),
        row("Woodmont", "CT", 60.0, area=7),
    ]
    geonames = {
        ("sanfrancisco", "CA"): [
            gn("San Francisco", "CA", 40.0, 900),
            gn("San Francisco", "CA", 49.8, 50),
        ],
        ("portland", "ME"): [gn("Portland", "ME", 61.0, 66_000)],
    }
    selection = bp.select_places(census, geonames, set(), on_land)
    moved = row("San Francisco", "CA", 49.8, 50, area=120)
    assert selection.rows == [moved]
    assert selection.relocated == [moved]
    assert selection.dropped == [census[1], census[2], gn("Portland", "ME", 61.0, 66_000)]


def test_places_csv_is_sorted_and_round_trips(tmp_path: Path) -> None:
    rows = [
        bp.PlaceRow("Zeta", "IL", 41.123456789, -87.5, 10, "census"),
        bp.PlaceRow("Alpha", "IL", 40.0, -88.0, 20, "geonames"),
        bp.PlaceRow("Beta", "AK", 61.0, -150.0, 5, "census"),
        bp.PlaceRow("Alpha", "IL", 41.0, -88.0, 20, "census", area=9),
        bp.PlaceRow("Alpha", "IL", 42.0, -88.0, 20, "census", area=99),
    ]
    path = tmp_path / "places.csv"
    bp.write_places(rows, path)
    with path.open(newline="", encoding="utf-8") as handle:
        written = list(csv.DictReader(handle))
    # Namesakes: most populous first, then the largest land area.
    assert [(r["name"], r["lat"]) for r in written] == [
        ("Beta", "61"),
        ("Alpha", "42"),
        ("Alpha", "41"),
        ("Alpha", "40"),
        ("Zeta", "41.123457"),
    ]
    assert written[4] == {
        "name": "Zeta",
        "state": "IL",
        "lat": "41.123457",
        "lng": "-87.5",
        "rank": "10",
        "source": "census",
    }


# A minimal ESRI shapefile: one polygon record per state, rings clockwise like the source.
def shapefile(states: list[tuple[str, list[list[tuple[float, float]]]]]) -> tuple[bytes, bytes]:
    records = b""
    for number, (_, rings) in enumerate(states, start=1):
        points = [point for ring in rings for point in ring]
        parts, offset = [], 0
        for ring in rings:
            parts.append(offset)
            offset += len(ring)
        content = struct.pack("<i4d2i", 5, 0, 0, 0, 0, len(rings), len(points))
        content += struct.pack(f"<{len(parts)}i", *parts)
        content += b"".join(struct.pack("<2d", x, y) for x, y in points)
        records += struct.pack(">2i", number, len(content) // 2) + content
    header = struct.pack(">7i", 9994, 0, 0, 0, 0, 0, (100 + len(records)) // 2)
    header += struct.pack("<2i4d4d", 1000, 5, 0, 0, 0, 0, 0, 0, 0, 0)
    fields = struct.pack("<11sc4xB15x", b"STATEFP", b"C", 2)
    fields += struct.pack("<11sc4xB15x", b"STUSPS", b"C", 2)
    record_length = 1 + 2 + 2
    dbf = struct.pack("<B3BIHH20x", 3, 124, 1, 1, len(states), 32 + 64 + 1, record_length)
    dbf += fields + b"\r"
    dbf += b"".join(b" " + b"00" + code.encode() for code, _ in states) + b"\x1a"
    return header + records, dbf


SQUARE_CW = [(0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0)]


def wiggly_ring_cw() -> list[tuple[float, float]]:
    # A square whose top edge carries tiny wiggles that simplification removes.
    top = [(x / 10, 1.0 + (0.00001 if x % 2 else 0.0)) for x in range(11)]
    return [(0.0, 0.0), *top, (1.0, 0.0), (0.0, 0.0)]


def test_read_states_keeps_rings_per_state() -> None:
    shp, dbf = shapefile([("IL", [SQUARE_CW]), ("PR", [SQUARE_CW, SQUARE_CW])])
    assert bp.read_states(shp, dbf) == [("IL", [SQUARE_CW]), ("PR", [SQUARE_CW, SQUARE_CW])]


def test_boundary_keeps_states_and_dc_and_simplifies_rings() -> None:
    triangle = [(5.0, 5.0), (5.0, 6.0), (6.0, 5.0), (5.0, 5.0)]
    states = [("IL", [wiggly_ring_cw(), triangle]), ("PR", [SQUARE_CW])]
    feature = bp.boundary_feature(states, tolerance=0.001, precision=5)
    assert feature["properties"]["edge_tolerance_degrees"] == pytest.approx(0.00101)
    polygons = feature["geometry"]["coordinates"]
    assert feature["geometry"]["type"] == "MultiPolygon"
    # Exterior rings are counter-clockwise in GeoJSON (RFC 7946), the reverse of shapefiles.
    assert polygons == [
        [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [0.0, 0.0]]],
        [[[5.0, 5.0], [6.0, 5.0], [5.0, 6.0], [5.0, 5.0]]],
    ]


def test_boundary_keeps_a_ring_that_simplification_would_collapse() -> None:
    sliver = [(0.0, 0.0), (0.0, 0.0001), (0.0001, 0.0001), (0.0001, 0.0), (0.0, 0.0)]
    feature = bp.boundary_feature([("HI", [sliver])], tolerance=0.001, precision=5)
    [[ring]] = feature["geometry"]["coordinates"]
    assert len(ring) == 5


def test_boundary_refuses_holes_which_the_source_does_not_have() -> None:
    counter_clockwise = list(reversed(SQUARE_CW))
    with pytest.raises(ValueError, match="counter-clockwise"):
        bp.boundary_feature([("IL", [counter_clockwise])], tolerance=0.001, precision=5)


def zipped(path: Path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def test_main_builds_both_files_from_the_downloaded_archives(tmp_path: Path) -> None:
    census = "\n".join(
        [
            CENSUS_HEADER,
            census_line("IL", "Chicago city", "25", 589_000_000, (41.837, -87.6847)),
            census_line("ME", "Islet town", "43", 5, (55.0, -70.0)),
        ]
    )
    geonames = "\n".join(
        [geonames_line(1, "Hamlet", "IN", 0), geonames_line(2, "Brooklyn", "NY", 2_000_000)]
    )
    fuel = tmp_path / "fuel.csv"
    fuel.write_text(
        "﻿OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"
        "1,A,I-80,Chicago,IL,1,3.1\n2,B,I-65,Hamlet,IN,1,3.2\n",
        encoding="utf-8",
    )
    continent = [(-130.0, 20.0), (-130.0, 50.0), (-60.0, 50.0), (-60.0, 20.0), (-130.0, 20.0)]
    shp, dbf = shapefile([("IL", [continent])])
    out = tmp_path / "out"
    out.mkdir()
    argv = [
        "--gazetteer-zip",
        str(zipped(tmp_path / "g.zip", {"2025_Gaz_place_national.txt": census.encode()})),
        "--geonames-zip",
        str(zipped(tmp_path / "n.zip", {"US.txt": geonames.encode(), "readme.txt": b""})),
        "--states-zip",
        str(zipped(tmp_path / "s.zip", {"cb_2024_us_state_500k.shp": shp, "x.dbf": dbf})),
        "--fuel-prices",
        str(fuel),
        "--out-dir",
        str(out),
    ]
    stdout = io.StringIO()
    assert bp.main(argv, stdout) == 0
    places = (out / "us_places.csv").read_text(encoding="utf-8").splitlines()
    assert places == [
        "name,state,lat,lng,rank,source",
        "Chicago,IL,41.837,-87.6847,0,census",
        "Hamlet,IN,40.5,-80.25,0,geonames",
        "Brooklyn,NY,40.5,-80.25,2000000,geonames",
    ]
    boundary = json.loads((out / "us_boundary.geojson").read_text(encoding="utf-8"))
    assert boundary["geometry"]["coordinates"] == [
        [[[-130.0, 20.0], [-60.0, 20.0], [-60.0, 50.0], [-130.0, 50.0], [-130.0, 20.0]]]
    ]
    report = stdout.getvalue()
    assert "census rows: 2" in report
    assert "dropped, off land: Islet, ME" in report
    assert "geonames rows added: 2" in report
    assert "boundary polygons: 1" in report


def test_main_fails_when_an_archive_lacks_the_expected_member(tmp_path: Path) -> None:
    empty = zipped(tmp_path / "e.zip", {"other.txt": b""})
    with pytest.raises(ValueError, match="no member ending in"):
        bp.main(
            [
                "--gazetteer-zip",
                str(empty),
                "--geonames-zip",
                str(empty),
                "--states-zip",
                str(empty),
                "--fuel-prices",
                str(tmp_path / "missing.csv"),
                "--out-dir",
                str(tmp_path),
            ],
            io.StringIO(),
        )
