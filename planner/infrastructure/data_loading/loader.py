"""Replace the stored places and stations with the committed reference data, atomically."""

import statistics
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

from django.db import transaction

from planner.domain.models import Coordinate
from planner.infrastructure.data_loading.files import ReferenceDataError
from planner.infrastructure.data_loading.fuel_prices import (
    Rejection,
    StationRow,
    read_price_list,
)
from planner.infrastructure.data_loading.places import (
    PlaceEntry,
    PlaceTable,
    add_overrides,
    read_places,
)
from planner.infrastructure.data_loading.station_overrides import (
    StationOverride,
    read_station_overrides,
)
from planner.infrastructure.models import GeocodeSource, Place, Station

_BATCH_SIZE = 1000
# A namesake is chosen by its racks only when it is at most this fraction of the runner-up's
# distance from them; racks are regional and some span several hundred miles.
_RACK_MARGIN = 0.5


@dataclass(frozen=True, slots=True)
class ReferenceFiles:
    fuel_prices: Path
    places: Path
    place_overrides: Path
    station_overrides: Path

    @classmethod
    def in_directory(cls, directory: Path) -> Self:
        return cls(
            fuel_prices=directory / "fuel-prices-for-be-assessment.csv",
            places=directory / "us_places.csv",
            place_overrides=directory / "place_overrides.csv",
            station_overrides=directory / "station_overrides.csv",
        )


@dataclass(frozen=True, slots=True)
class LoadReport:
    rows_read: int
    rejected: list[Rejection]
    outside_usa: dict[str, int]
    duplicate_rows_merged: int
    stations_by_source: dict[str, int]
    unmatched: list[tuple[int, str, str]]  # (OPIS id, city, state)
    stations_resolved_by_rack: int  # at a shared place name, placed by their rack neighbours
    unresolved_namesakes: list[tuple[int, str, str]]  # shared name, racks do not tell
    station_overrides: int
    place_overrides: int
    place_namesakes_dropped: int
    places_stored: int
    stations_stored: int
    elapsed_seconds: float

    def summary(self) -> list[str]:
        outside = ", ".join(
            f"{region} {count}" for region, count in sorted(self.outside_usa.items())
        )
        sources = ", ".join(
            f"{source} {count}" for source, count in sorted(self.stations_by_source.items())
        )
        return [
            f"Price list rows read: {self.rows_read}",
            f"Rows rejected: {len(self.rejected)}",
            *(f"  line {r.line}: {r.reason}" for r in self.rejected),
            f"Rows outside the 50 states and DC: {sum(self.outside_usa.values())} ({outside})",
            f"Duplicate rows merged into their station: {self.duplicate_rows_merged}",
            f"Stations geocoded: {sum(self.stations_by_source.values())} ({sources})",
            f"Stations at a shared place name, placed by their rack: "
            f"{self.stations_resolved_by_rack}",
            f"Stations at a shared place name their racks do not tell apart: "
            f"{len(self.unresolved_namesakes)}",
            *(f"  {id_}: {city}, {state}" for id_, city, state in self.unresolved_namesakes),
            f"Stations placed by a station override: {self.station_overrides}",
            f"Stations without a known location: {len(self.unmatched)}",
            *(f"  {id_}: {city}, {state}" for id_, city, state in self.unmatched),
            f"Places stored: {self.places_stored} (overrides {self.place_overrides}, "
            f"namesakes behind a more populous one {self.place_namesakes_dropped})",
            f"Stations stored: {self.stations_stored}",
            f"Elapsed: {self.elapsed_seconds:.2f} s",
        ]


class LoadRefusedError(Exception):
    """The load found problems that stop it; nothing was written."""

    def __init__(self, problems: list[str], report: LoadReport) -> None:
        super().__init__("; ".join(problems) + "; nothing was written.")
        self.report = report


def load_reference_data(files: ReferenceFiles, *, strict: bool) -> LoadReport:
    """Geocode the price list's US stations and store them with the place table.

    Nothing is written when no station would be left. Strict mode also refuses, writing
    nothing, if any row is rejected, any station has no known location, or a station's place
    name is shared by several places and its racks do not tell them apart. Otherwise those
    stations are skipped (unlocated) or take the most populous namesake, and are reported.
    """
    started = time.perf_counter()
    places = read_places(files.places)
    place_overrides = add_overrides(files.place_overrides, places)
    prices = read_price_list(files.fuel_prices)
    station_overrides = read_station_overrides(files.station_overrides)
    _check_overridden_stations_exist(files.station_overrides, station_overrides, prices.stations)
    located = _locate(prices.stations, places, station_overrides)

    problems = _problems(prices.rejected, located) if strict else []
    if not located.stations:
        problems.append("no stations to store")
    if not problems:
        _replace(places, located.stations)
    report = LoadReport(
        rows_read=prices.rows_read,
        rejected=prices.rejected,
        outside_usa=dict(prices.outside_usa),
        duplicate_rows_merged=prices.duplicate_rows_merged,
        stations_by_source=dict(Counter(s.geocode_source for s in located.stations)),
        unmatched=located.unmatched,
        stations_resolved_by_rack=located.resolved_by_rack,
        unresolved_namesakes=located.unresolved,
        station_overrides=len(station_overrides),
        place_overrides=place_overrides,
        place_namesakes_dropped=places.namesakes_dropped,
        places_stored=0 if problems else len(places.entries()),
        stations_stored=0 if problems else len(located.stations),
        elapsed_seconds=time.perf_counter() - started,
    )
    if problems:
        raise LoadRefusedError(problems, report)
    return report


@dataclass
class _Located:
    stations: list[Station] = field(default_factory=list)
    unmatched: list[tuple[int, str, str]] = field(default_factory=list)
    unresolved: list[tuple[int, str, str]] = field(default_factory=list)
    resolved_by_rack: int = 0


def _check_overridden_stations_exist(
    path: Path, overrides: dict[int, StationOverride], rows: list[StationRow]
) -> None:
    """A stale override (its station gone from the price list) fails the load."""
    known = {row.id for row in rows}
    for override in overrides.values():
        if override.id not in known:
            raise ReferenceDataError(
                f"{path.name} line {override.line}: station {override.id} is not a US station"
                " in the price list."
            )


def _locate(
    rows: list[StationRow], places: PlaceTable, overrides: dict[int, StationOverride]
) -> _Located:
    """Give each station its override's location, or else the coordinates of its city.

    When the city's name is shared by several places in the state, the station takes the
    namesake clearly nearest to the stations on the same OPIS racks whose city is
    unambiguous: a rack is a regional fuel terminal market, so its stations cluster. The
    median of those stations is the rack's centre, so a few far-off ones do not move it. A
    city's stations share their racks, so one on a rack with no other stations still
    resolves with its neighbours.
    """
    located = _Located()
    candidates: dict[int, list[PlaceEntry]] = {}
    rack_anchors: defaultdict[str, list[Coordinate]] = defaultdict(list)
    city_racks: defaultdict[tuple[str, str], set[str]] = defaultdict(set)
    for row in rows:
        if override := overrides.get(row.id):
            located.stations.append(_station(row, override.location, GeocodeSource.MANUAL))
            continue
        namesakes = places.find(row.city, row.state)
        if not namesakes:
            located.unmatched.append((row.id, row.city, row.state))
            continue
        candidates[row.id] = namesakes
        if len(namesakes) == 1 and row.rack:
            rack_anchors[row.rack].append(namesakes[0].location)
        elif row.rack:
            city_racks[_slot(namesakes)].add(row.rack)
    for row in rows:
        namesakes = candidates.get(row.id, [])
        if len(namesakes) > 1:
            racks = city_racks[_slot(namesakes)]
            anchors = [anchor for rack in sorted(racks) for anchor in rack_anchors[rack]]
            if chosen := _clearly_nearest(namesakes, anchors):
                located.resolved_by_rack += 1
                namesakes = [chosen]
            else:
                located.unresolved.append((row.id, row.city, row.state))
        if namesakes:
            place = namesakes[0]
            located.stations.append(_station(row, place.location, place.source))
    located.stations.sort(key=lambda station: station.id)
    return located


def _slot(namesakes: list[PlaceEntry]) -> tuple[str, str]:
    return namesakes[0].key, namesakes[0].state


def _clearly_nearest(namesakes: list[PlaceEntry], anchors: list[Coordinate]) -> PlaceEntry | None:
    if not anchors:
        return None
    centre = Coordinate(
        lat=statistics.median(anchor.lat for anchor in anchors),
        lng=statistics.median(anchor.lng for anchor in anchors),
    )
    (best, place), (runner_up, _) = sorted(
        ((place.location.distance_miles(centre), place) for place in namesakes),
        key=lambda pair: pair[0],
    )[:2]
    return place if best <= _RACK_MARGIN * runner_up else None


def _station(row: StationRow, location: Coordinate, source: str) -> Station:
    return Station(
        id=row.id,
        name=row.name,
        address=row.address,
        city=row.city,
        state=row.state,
        lat=location.lat,
        lng=location.lng,
        price=row.price,
        geocode_source=source,
    )


def _problems(rejected: list[Rejection], located: _Located) -> list[str]:
    problems = []
    if rejected:
        problems.append(f"{len(rejected)} rows were rejected")
    if located.unmatched:
        problems.append(f"{len(located.unmatched)} stations have no known location")
    if located.unresolved:
        problems.append(
            f"{len(located.unresolved)} stations are at a place name shared by several places"
            " that their racks do not tell apart"
        )
    return problems


def _replace(places: PlaceTable, stations: list[Station]) -> None:
    with transaction.atomic():
        Station.objects.all().delete()
        Place.objects.all().delete()
        Place.objects.bulk_create(
            (
                Place(
                    name_key=entry.key,
                    state=entry.state,
                    display_name=entry.name,
                    lat=entry.location.lat,
                    lng=entry.location.lng,
                    rank=entry.rank,
                    source=entry.source,
                )
                for entry in places.entries()
            ),
            batch_size=_BATCH_SIZE,
        )
        Station.objects.bulk_create(stations, batch_size=_BATCH_SIZE)
