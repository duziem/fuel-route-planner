"""The committed US place list and the hand-curated overrides, read into one lookup table."""

from dataclasses import dataclass
from pathlib import Path

from planner.domain.errors import OutOfRangeError
from planner.domain.models import Coordinate
from planner.domain.regions import US_STATE_CODES
from planner.infrastructure.data_loading.files import CsvRow, read_csv, row_error, row_values
from planner.infrastructure.models import GeocodeSource
from planner.infrastructure.normalize import lookup_keys, place_key

PLACE_COLUMNS = ("name", "state", "lat", "lng", "rank", "source")
OVERRIDE_COLUMNS = ("city", "state", "lat", "lng", "source_note")
_GAZETTEER_SOURCES = frozenset({GeocodeSource.CENSUS, GeocodeSource.GEONAMES})


@dataclass(frozen=True, slots=True)
class PlaceEntry:
    key: str
    name: str
    state: str
    location: Coordinate
    rank: int
    source: GeocodeSource


class PlaceTable:
    """Places by (name key, state). Namesakes are kept, highest rank first (the first listed
    on ties); the first is the one a typed name resolves to."""

    def __init__(self) -> None:
        self._namesakes: dict[tuple[str, str], list[PlaceEntry]] = {}

    def add(self, entry: PlaceEntry) -> None:
        namesakes = self._namesakes.setdefault((entry.key, entry.state), [])
        namesakes.append(entry)
        namesakes.sort(key=lambda place: -place.rank)  # stable: the first listed wins ties

    def __contains__(self, slot: tuple[str, str]) -> bool:
        return slot in self._namesakes

    def find(self, name: str, state: str) -> list[PlaceEntry]:
        """Every place the name can mean in the state, best first; empty when unknown."""
        for key in lookup_keys(name):
            if namesakes := self._namesakes.get((key, state)):
                return namesakes
        return []

    def entries(self) -> list[PlaceEntry]:
        return [namesakes[0] for namesakes in self._namesakes.values()]

    @property
    def namesakes_dropped(self) -> int:
        return sum(len(namesakes) for namesakes in self._namesakes.values()) - len(self._namesakes)


def read_places(path: Path) -> PlaceTable:
    table = PlaceTable()
    for row in read_csv(path, PLACE_COLUMNS):
        values = row_values(path, row, PLACE_COLUMNS)
        source = values["source"].strip()
        if source not in _GAZETTEER_SOURCES:
            raise row_error(path, row, f"unknown source {source!r}")
        table.add(_entry(path, row, values["name"], values, GeocodeSource(source)))
    return table


def add_overrides(path: Path, table: PlaceTable) -> int:
    """Add hand-curated places for names the gazetteers lack. Returns how many were added.

    An override must not shadow a gazetteer place: it would silently move every station and
    lookup of that name, so a stale override after a gazetteer rebuild fails the load instead.
    """
    seen: set[tuple[str, str]] = set()
    for row in read_csv(path, OVERRIDE_COLUMNS):
        values = row_values(path, row, OVERRIDE_COLUMNS)
        if not values["source_note"].strip():
            raise row_error(path, row, "missing source note")
        entry = _entry(path, row, values["city"], values, GeocodeSource.MANUAL)
        slot = (entry.key, entry.state)
        if slot in seen:
            raise row_error(path, row, "duplicate override")
        if slot in table:
            raise row_error(
                path, row, f"'{entry.name}, {entry.state}' is already a known place; remove it"
            )
        seen.add(slot)
        table.add(entry)
    return len(seen)


def _entry(
    path: Path, row: CsvRow, name: str, values: dict[str, str], source: GeocodeSource
) -> PlaceEntry:
    name = " ".join(name.split())
    state = values["state"].strip().upper()
    key = place_key(name)
    if not key:
        raise row_error(path, row, "name has no letters or digits")
    if state not in US_STATE_CODES:
        raise row_error(path, row, f"unknown state {state!r}")
    try:
        location = Coordinate(lat=float(values["lat"]), lng=float(values["lng"]))
        rank = int(values.get("rank", "0"))
    except OutOfRangeError as error:
        raise row_error(path, row, str(error)) from error
    except ValueError as error:
        raise row_error(path, row, "invalid number") from error
    return PlaceEntry(key, name, state, location, rank, source)
