"""Regenerate data/us_places.csv and data/us_boundary.geojson from public sources.

Sources (downloaded by `make build-places`):
- Census Gazetteer 2025 places (public domain): every incorporated place and CDP.
- GeoNames US dump (CC BY 4.0): populated places missing from the Census file that have at
  least 1,000 people, or that a station city in the fuel price list needs.
- Census cartographic boundary file cb_2024_us_state_500k (public domain): the outline of the
  50 states and DC.

Run with the project virtualenv: python -I scripts/build_places.py --help
"""

import argparse
import csv
import io
import itertools
import json
import math
import re
import struct
import sys
import zipfile
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import IO, Any

# Isolated mode leaves the project off sys.path; the shared name normaliser and line
# simplification live in the application package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

from planner.domain.boundary import Boundary
from planner.domain.geo import simplify
from planner.domain.models import Coordinate
from planner.domain.regions import US_STATE_CODES
from planner.infrastructure.normalize import lookup_keys, place_key

GEONAMES_MIN_POPULATION = 1_000
# A GeoNames namesake this close to a Census place's internal point is the same town.
TOWN_MATCH_MILES = 25.0
# A town centre may sit this many equivalent radii (the radius of a circle with the place's
# land area) from the internal point, and always this many miles. Farther, the GeoNames
# point is more likely misplaced than the Census one (Sunrise, FL is placed on the beach),
# unless it is a seat of government: those points are reliable, and annexed land can put a
# seat's internal point far from the town (Monahans, TX: 12 mi).
TOWN_CENTRE_RADII = 3.0
TOWN_CENTRE_MIN_MILES = 1.0
# Namesakes closer than this are one town listed twice (the city and village of Superior,
# WI; a GeoNames duplicate of a Census place); keeping both would make the name ambiguous.
SAME_TOWN_MILES = 10.0
# A GeoNames town sharing a Census name is added only when it is this many times as populous
# as every Census namesake: only then does a typed name resolve to it, and GeoNames counts for
# small places are unreliable (an Oak Grove, KY hamlet is listed with 7,989 people).
LARGER_TOWN_FACTOR = 2
OFF_LAND_MATCH_MILES = 50.0
_METRES_PER_MILE = 1609.344
# ~110 m north-south; keeps the committed outline small while staying well inside the
# precision of a city-level location.
BOUNDARY_TOLERANCE_DEGREES = 0.001
BOUNDARY_PRECISION = 5

_PLACE_TYPES = (
    "city and borough",
    "consolidated government",
    "unified government",
    "metropolitan government",
    "metro government",
    "urban county",
    "municipality",
    "corporation",
    "borough",
    "village",
    "town",
    "city",
    "CDP",
)
# Consolidated city-county governments ("Nashville-Davidson", "Louisville/Jefferson County")
# are known by their first part. Only these legal forms are split, so "Winston-Salem" stays.
_CONSOLIDATED_LSAD = frozenset({"00", "UG", "UC", "MG", "CG"})
_CONSOLIDATED_SPLIT = re.compile(r"[-/,]")
_BRACKETED = re.compile(r"(?P<legal>.+?) \((?P<common>[^()]+)\)")
_EXTRA_ALIASES = {("HI", "Urban Honolulu"): "Honolulu", ("ID", "Boise City"): "Boise"}
# Historical, abandoned and destroyed populated places.
_GEONAMES_GONE = frozenset({"PPLH", "PPLQ", "PPLW"})
# A section of a populated place: a neighbourhood such as Kensington, Brooklyn.
_GEONAMES_SECTION = "PPLX"
# Seats of a state, county or lower division, and the national capital.
_GEONAMES_SEAT_PREFIXES = ("PPLA", "PPLC")
_CENSUS_COLUMNS = ("USPS", "NAME", "LSAD", "ALAND", "INTPTLAT", "INTPTLONG")
_SHAPE_POLYGON = 5
_SHAPE_NULL = 0
_DBF_FIELDS_END = 0x0D


@dataclass(frozen=True)
class PlaceRow:
    name: str
    state: str
    lat: float
    lng: float
    rank: int  # population (from GeoNames); the most populous namesake in a state wins
    source: str  # the list the name comes from
    area: int = 0  # Census land area in m2
    feature: str = ""  # GeoNames feature code


def census_names(name: str, lsad: str, state: str) -> list[str]:
    """Names people use for a Census place: the legal name without its type, plus aliases."""
    base = name.removesuffix(" (balance)")
    for place_type in _PLACE_TYPES:
        if base.endswith(f" {place_type}"):
            base = base.removesuffix(f" {place_type}")
            break
    # "Bath (Berkeley Springs)": the legal name and the name in common use.
    if bracketed := _BRACKETED.fullmatch(base):
        return [bracketed["legal"], bracketed["common"]]
    names = [base]
    if lsad in _CONSOLIDATED_LSAD:
        head = _CONSOLIDATED_SPLIT.split(base)[0].strip()
        if head != base:
            names.append(head)
    if extra := _EXTRA_ALIASES.get((state, base)):
        names.append(extra)
    return names


def read_census(lines: Iterable[str]) -> list[PlaceRow]:
    reader = csv.reader(lines, delimiter="|")
    header = [column.strip() for column in next(reader)]
    missing = [column for column in _CENSUS_COLUMNS if column not in header]
    if missing:
        raise ValueError(f"Census gazetteer is missing columns: {', '.join(missing)}")
    rows: list[PlaceRow] = []
    for values in reader:
        record = dict(zip(header, (value.strip() for value in values), strict=True))
        state = record["USPS"]
        if state not in US_STATE_CODES:
            continue
        rows.extend(
            PlaceRow(
                name,
                state,
                float(record["INTPTLAT"]),
                float(record["INTPTLONG"]),
                0,
                "census",
                int(record["ALAND"]),
            )
            for name in census_names(record["NAME"], record["LSAD"], state)
        )
    return rows


def needed_station_keys(
    fuel_lines: Iterable[str], known: set[tuple[str, str]]
) -> set[tuple[str, str]]:
    """Lookup keys of US station cities that no known place matches."""
    needed: set[tuple[str, str]] = set()
    for row in csv.DictReader(fuel_lines):
        state = row["State"].strip().upper()
        if state not in US_STATE_CODES:
            continue
        keys = lookup_keys(row["City"])
        if not any((key, state) in known for key in keys):
            needed.update((key, state) for key in keys)
    return needed


def read_geonames(lines: Iterable[str]) -> dict[tuple[str, str], list[PlaceRow]]:
    """Current GeoNames populated places by (name key, state), most populous first and then
    by lowest GeoNames id."""
    found: dict[tuple[str, str], list[tuple[int, int, PlaceRow]]] = {}
    for line in lines:
        fields = line.rstrip("\n").split("\t")
        name, feature_class, feature_code, state = fields[1], fields[6], fields[7], fields[10]
        if feature_class != "P" or feature_code in _GEONAMES_GONE or state not in US_STATE_CODES:
            continue
        key = (place_key(name), state)
        if not key[0]:
            continue
        population, geoname_id = int(fields[14] or 0), int(fields[0])
        row = PlaceRow(
            name,
            state,
            float(fields[4]),
            float(fields[5]),
            population,
            "geonames",
            feature=feature_code,
        )
        found.setdefault(key, []).append((-population, geoname_id, row))
    return {key: [row for *_, row in sorted(rows)] for key, rows in found.items()}


@dataclass(frozen=True)
class Selection:
    rows: list[PlaceRow]
    repointed: int  # Census places moved to their GeoNames town centre
    relocated: list[PlaceRow]  # Census places moved from water to a namesake on land
    dropped: list[PlaceRow]  # off land with no namesake on land nearby


def select_places(
    census: Sequence[PlaceRow],
    geonames: dict[tuple[str, str], list[PlaceRow]],
    needed: set[tuple[str, str]],
    on_land: Callable[[float, float], bool],
) -> Selection:
    """Census places, then GeoNames places the Census file lacks that are large enough or that
    a station city needs (every namesake, so the loader can tell them apart), and GeoNames
    towns that share a Census name but lie beyond TOWN_MATCH_MILES of it and are
    LARGER_TOWN_FACTOR times its population.

    A Census internal point is a geometric centre: for sprawling places it can sit miles from
    the town and its highways (Yuma's is 16 mi from the city), and for some it is in water
    (San Francisco's includes the Farallon Islands). A Census place therefore takes the
    population of its most populous GeoNames namesake within TOWN_MATCH_MILES and, when that
    namesake is a town of GEONAMES_MIN_POPULATION or more at a plausible distance for the
    place's size, its point. Namesakes within SAME_TOWN_MILES of a better one are dropped.
    """
    rows: list[PlaceRow] = []
    relocated: list[PlaceRow] = []
    dropped: list[PlaceRow] = []
    repointed = 0
    for place in census:
        namesakes = geonames.get((place_key(place.name), place.state), [])
        at_town = _at_town_centre(place, namesakes)
        repointed += (at_town.lat, at_town.lng) != (place.lat, place.lng)
        if on_land(at_town.lat, at_town.lng):
            rows.append(at_town)
            continue
        ashore = [n for n in namesakes if on_land(n.lat, n.lng)]
        alternative = _nearest(at_town, ashore, OFF_LAND_MATCH_MILES)
        if alternative is None:
            dropped.append(at_town)
            continue
        moved = replace(at_town, lat=alternative.lat, lng=alternative.lng, rank=alternative.rank)
        rows.append(moved)
        relocated.append(moved)
    known: dict[tuple[str, str], list[PlaceRow]] = {}
    for place in [*rows, *dropped]:  # the Census places, with their town's population
        known.setdefault((place_key(place.name), place.state), []).append(place)
    for key, namesakes in geonames.items():
        for place in namesakes:
            if key in known:
                if not _larger_town_beside(place, known[key]):
                    continue
            elif key not in needed and place.rank < GEONAMES_MIN_POPULATION:
                continue
            (rows if on_land(place.lat, place.lng) else dropped).append(place)
    return Selection(_distinct_towns(rows), repointed, relocated, dropped)


def _larger_town_beside(place: PlaceRow, census_namesakes: list[PlaceRow]) -> bool:
    """A town of its own far from its Census namesakes and much larger (Shelby Township, MI
    beside Shelby village), never a section of another city."""
    return (
        place.rank >= GEONAMES_MIN_POPULATION
        and place.feature != _GEONAMES_SECTION
        and place.rank >= LARGER_TOWN_FACTOR * max(c.rank for c in census_namesakes)
        and _nearest(place, census_namesakes, TOWN_MATCH_MILES) is None
    )


def _at_town_centre(place: PlaceRow, namesakes: list[PlaceRow]) -> PlaceRow:
    here = Coordinate(place.lat, place.lng)
    nearby = [
        (here.distance_miles(Coordinate(town.lat, town.lng)), town)
        for town in namesakes
        if town.feature != _GEONAMES_SECTION
    ]
    nearby = [(miles, town) for miles, town in nearby if miles <= TOWN_MATCH_MILES]
    if not nearby:
        return place
    miles, town = min(nearby, key=lambda pair: (-pair[1].rank, pair[0]))
    radius = math.sqrt(place.area / math.pi) / _METRES_PER_MILE
    plausible = town.feature.startswith(_GEONAMES_SEAT_PREFIXES) or miles <= max(
        TOWN_CENTRE_MIN_MILES, TOWN_CENTRE_RADII * radius
    )
    if town.rank >= GEONAMES_MIN_POPULATION and plausible:
        return replace(place, lat=town.lat, lng=town.lng, rank=town.rank)
    return replace(place, rank=town.rank)


def _distinct_towns(rows: list[PlaceRow]) -> list[PlaceRow]:
    """Rows without namesakes within SAME_TOWN_MILES of a better one (Census first, then the
    most populous, then the largest), in their original order."""
    by_slot: dict[tuple[str, str], list[int]] = {}
    for index, place in enumerate(rows):
        by_slot.setdefault((place_key(place.name), place.state), []).append(index)
    kept: set[int] = set()
    for indexes in by_slot.values():
        towns: list[PlaceRow] = []
        for index in sorted(indexes, key=lambda i: _town_order(rows[i])):
            if _nearest(rows[index], towns, SAME_TOWN_MILES) is None:
                towns.append(rows[index])
                kept.add(index)
    return [place for index, place in enumerate(rows) if index in kept]


def _town_order(place: PlaceRow) -> tuple[bool, int, int]:
    return place.source != "census", -place.rank, -place.area


def _nearest(place: PlaceRow, candidates: Iterable[PlaceRow], max_miles: float) -> PlaceRow | None:
    here = Coordinate(place.lat, place.lng)
    distances = [(here.distance_miles(Coordinate(c.lat, c.lng)), c) for c in candidates]
    within = [(miles, c) for miles, c in distances if miles <= max_miles]
    return min(within, key=lambda pair: pair[0])[1] if within else None


def write_places(rows: Iterable[PlaceRow], path: Path) -> None:
    ordered = sorted(
        rows, key=lambda r: (r.state, r.name, -r.rank, -r.area, r.source, r.lat, r.lng)
    )
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["name", "state", "lat", "lng", "rank", "source"])
        for row in ordered:
            writer.writerow(
                [
                    row.name,
                    row.state,
                    _number(row.lat, 6),
                    _number(row.lng, 6),
                    row.rank,
                    row.source,
                ]
            )


Ring = list[tuple[float, float]]


def read_states(shp: bytes, dbf: bytes) -> list[tuple[str, list[Ring]]]:
    """(STUSPS, rings) per record of a polygon shapefile and its attribute table."""
    codes = _dbf_column(dbf, "STUSPS")
    shapes = []
    position = 100
    while position < len(shp):
        _, length = struct.unpack(">2i", shp[position : position + 8])
        content = shp[position + 8 : position + 8 + 2 * length]
        position += 8 + 2 * length
        shapes.append(_polygon_rings(content))
    if len(shapes) != len(codes):
        raise ValueError(f"{len(shapes)} shapes but {len(codes)} attribute records")
    return list(zip(codes, shapes, strict=True))


def _polygon_rings(content: bytes) -> list[Ring]:
    (shape_type,) = struct.unpack("<i", content[:4])
    if shape_type == _SHAPE_NULL:
        return []
    if shape_type != _SHAPE_POLYGON:
        raise ValueError(f"expected polygon shapes, found shape type {shape_type}")
    part_count, point_count = struct.unpack("<2i", content[36:44])
    parts = struct.unpack(f"<{part_count}i", content[44 : 44 + 4 * part_count])
    start = 44 + 4 * part_count
    values = struct.unpack(f"<{2 * point_count}d", content[start : start + 16 * point_count])
    points = list(zip(values[0::2], values[1::2], strict=True))
    bounds = [*parts, point_count]
    return [points[first:last] for first, last in itertools.pairwise(bounds)]


def _dbf_column(dbf: bytes, column: str) -> list[str]:
    record_count, header_length, record_length = struct.unpack("<IHH", dbf[4:12])
    offset, fields = 32, {}
    position = 1  # each record starts with a deletion flag
    while dbf[offset] != _DBF_FIELDS_END:
        name = dbf[offset : offset + 11].split(b"\0")[0].decode("ascii")
        width = dbf[offset + 16]
        fields[name] = (position, width)
        position += width
        offset += 32
    start, width = fields[column]
    values = []
    for index in range(record_count):
        record = header_length + index * record_length
        values.append(dbf[record + start : record + start + width].decode("ascii").strip())
    return values


def boundary_feature(
    states: Sequence[tuple[str, Sequence[Ring]]], tolerance: float, precision: int
) -> dict[str, Any]:
    """One GeoJSON MultiPolygon of the 50 states and DC, each ring simplified.

    Points inside the source outline stay within `edge_tolerance_degrees` of the simplified
    one, so the boundary check treats that distance as inside.
    """
    polygons = []
    for code, rings in sorted(states, key=lambda state: state[0]):
        if code not in US_STATE_CODES:
            continue
        for ring in rings:
            if _signed_area(ring) >= 0:
                raise ValueError(f"counter-clockwise ring (a hole) in {code}; holes unsupported")
            points = np.asarray(ring, dtype=np.float64)
            simplified = simplify(points, tolerance)
            # Rings smaller than the tolerance collapse; keep them whole instead of losing them.
            kept = simplified if len(simplified) >= 4 else points  # noqa: PLR2004 - closed triangle
            polygons.append(
                [[[round(x, precision), round(y, precision)] for x, y in kept[::-1].tolist()]]
            )
    return {
        "type": "Feature",
        "properties": {
            "name": "United States: 50 states and DC",
            "source": "US Census Bureau cartographic boundary file cb_2024_us_state_500k",
            "simplify_tolerance_degrees": tolerance,
            "edge_tolerance_degrees": tolerance + 10**-precision,
        },
        "geometry": {"type": "MultiPolygon", "coordinates": polygons},
    }


def _signed_area(ring: Ring) -> float:
    """Twice the signed area; positive for counter-clockwise rings."""
    return sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in itertools.pairwise(ring))


def _number(value: float, digits: int) -> str:
    return f"{round(value, digits):.{digits}f}".rstrip("0").rstrip(".")


def _member(archive: zipfile.ZipFile, suffix: str) -> str:
    for name in archive.namelist():
        if name.endswith(suffix):
            return name
    raise ValueError(f"{archive.filename} has no member ending in {suffix!r}")


def main(argv: Sequence[str], stdout: IO[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--gazetteer-zip", type=Path, required=True)
    parser.add_argument("--geonames-zip", type=Path, required=True)
    parser.add_argument("--states-zip", type=Path, required=True)
    parser.add_argument("--fuel-prices", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args(argv)

    with zipfile.ZipFile(args.gazetteer_zip) as archive:
        census_text = archive.read(_member(archive, "_Gaz_place_national.txt")).decode("utf-8")
    with zipfile.ZipFile(args.states_zip) as archive:
        states = read_states(
            archive.read(_member(archive, ".shp")), archive.read(_member(archive, ".dbf"))
        )
    with (
        zipfile.ZipFile(args.geonames_zip) as archive,
        archive.open(_member(archive, "US.txt")) as raw,
    ):
        geonames = read_geonames(io.TextIOWrapper(raw, encoding="utf-8"))
    census = read_census(census_text.splitlines())
    with args.fuel_prices.open(encoding="utf-8-sig", newline="") as fuel:
        needed = needed_station_keys(fuel, {(place_key(row.name), row.state) for row in census})

    feature = boundary_feature(states, BOUNDARY_TOLERANCE_DEGREES, BOUNDARY_PRECISION)
    polygons = feature["geometry"]["coordinates"]
    usa = Boundary(polygons, edge_tolerance=feature["properties"]["edge_tolerance_degrees"])
    selection = select_places(
        census, geonames, needed, lambda lat, lng: usa.contains(Coordinate(lat, lng))
    )

    write_places(selection.rows, args.out_dir / "us_places.csv")
    (args.out_dir / "us_boundary.geojson").write_text(
        json.dumps(feature, separators=(",", ":")) + "\n", encoding="utf-8"
    )
    added = sum(row.source == "geonames" for row in selection.rows)
    lines = [
        f"census rows: {len(census)}",
        f"geonames rows added: {added}",
        f"station city keys needing geonames: {len(needed)}",
        f"census places moved to their GeoNames town centre: {selection.repointed}",
        *(f"moved ashore to a namesake: {r.name}, {r.state}" for r in selection.relocated),
        *(f"dropped, off land: {r.name}, {r.state}" for r in selection.dropped),
        f"place rows written: {len(selection.rows)}",
        f"boundary polygons: {len(polygons)}",
        f"boundary points: {sum(len(polygon[0]) for polygon in polygons)}",
    ]
    stdout.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], sys.stdout))
