"""Hand-verified locations for stations their city name alone places wrongly."""

from dataclasses import dataclass
from pathlib import Path

from planner.domain.errors import OutOfRangeError
from planner.domain.models import Coordinate
from planner.infrastructure.data_loading.files import read_csv, row_error, row_values

STATION_OVERRIDE_COLUMNS = ("id", "lat", "lng", "source_note")


@dataclass(frozen=True, slots=True)
class StationOverride:
    line: int
    id: int
    location: Coordinate


def read_station_overrides(path: Path) -> dict[int, StationOverride]:
    overrides: dict[int, StationOverride] = {}
    for row in read_csv(path, STATION_OVERRIDE_COLUMNS):
        values = row_values(path, row, STATION_OVERRIDE_COLUMNS)
        if not values["source_note"].strip():
            raise row_error(path, row, "missing source note")
        try:
            station_id = int(values["id"])
            location = Coordinate(lat=float(values["lat"]), lng=float(values["lng"]))
        except OutOfRangeError as error:
            raise row_error(path, row, str(error)) from error
        except ValueError as error:
            raise row_error(path, row, "invalid number") from error
        if station_id in overrides:
            raise row_error(path, row, "duplicate override")
        overrides[station_id] = StationOverride(row.line, station_id, location)
    return overrides
