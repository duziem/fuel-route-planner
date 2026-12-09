"""Stations within a corridor around a route, placed at their route position.

Distances use a local equirectangular projection at each route sample: accurate to well under
1% at corridor scale (at most 10 miles), and cheap to vectorise.
"""

import math
from collections.abc import Iterable
from decimal import Decimal

import numpy as np
import numpy.typing as npt

from planner.domain.errors import OutOfRangeError
from planner.domain.geo import MILES_PER_DEGREE, FloatArray
from planner.domain.models import Candidate, Route, Station, to_hundredths

MIN_CORRIDOR_MILES = 0.5
MAX_CORRIDOR_MILES = 10.0
DEFAULT_STEP_MILES = 0.5

CELL_DEGREES = 0.1
_CELL_HEIGHT_MILES = CELL_DEGREES * MILES_PER_DEGREE
# Grid cells are encoded as row * stride + column; columns never exceed +-1800 plus padding.
_CELL_KEY_STRIDE = 100_000
# Stations compared against all samples at once; bounds memory to a few tens of MB.
_CHUNK_SIZE = 256

IntArray = npt.NDArray[np.int64]
BoolArray = npt.NDArray[np.bool_]


class StationIndex:
    """Immutable index of stations bucketed in a 0.1-degree grid."""

    def __init__(self, stations: Iterable[Station]) -> None:
        self._stations = tuple(stations)
        lon_lat = [(s.location.lng, s.location.lat) for s in self._stations]
        self._lon_lat = np.array(lon_lat, dtype=np.float64).reshape(-1, 2)
        self._cell_keys = _cell_keys(self._lon_lat)

    def __len__(self) -> int:
        return len(self._stations)

    def match(
        self,
        route: Route,
        corridor_miles: float,
        step_miles: float = DEFAULT_STEP_MILES,
    ) -> list[Candidate]:
        """Stations within `corridor_miles` of the route, one per route position, in route order.

        A station is placed at its nearest route sample within the first stretch of the route
        that passes it, so loops and out-and-back routes use the first pass. Stations sharing a
        position are reduced to the cheapest (lowest id on ties).
        """
        if not MIN_CORRIDOR_MILES <= corridor_miles <= MAX_CORRIDOR_MILES:
            raise OutOfRangeError(
                "corridor_miles", corridor_miles, f"{MIN_CORRIDOR_MILES}-{MAX_CORRIDOR_MILES}"
            )
        if not step_miles > 0:
            raise OutOfRangeError("step_miles", step_miles, "positive")
        miles, samples = route.resampled(step_miles)
        nearby = np.flatnonzero(np.isin(self._cell_keys, _corridor_cells(samples, corridor_miles)))
        sample_of, offsets = _assign(self._lon_lat[nearby], samples, corridor_miles)
        candidates = [
            Candidate(
                self._stations[nearby[i]], to_hundredths(miles[sample_of[i]]), float(offsets[i])
            )
            for i in np.flatnonzero(sample_of >= 0)
        ]
        return _cheapest_per_position(candidates)


def _cell_keys(lon_lat: FloatArray) -> IntArray:
    cells = np.floor(lon_lat / CELL_DEGREES).astype(np.int64)
    return _encode(rows=cells[:, 1], columns=cells[:, 0])


def _encode(rows: IntArray, columns: IntArray) -> IntArray:
    return rows * _CELL_KEY_STRIDE + columns


def _corridor_cells(samples: FloatArray, corridor_miles: float) -> IntArray:
    """Keys of every cell that may hold a station within the corridor of some sample."""
    cells = np.unique(np.floor(samples / CELL_DEGREES).astype(np.int64), axis=0)
    row_pad = math.ceil(corridor_miles / _CELL_HEIGHT_MILES)
    # Cells narrow towards the poles; the route's highest latitude gives the widest padding.
    widest_lat = float(np.abs(samples[:, 1]).max())
    narrowest_cell = _CELL_HEIGHT_MILES * math.cos(math.radians(widest_lat))
    column_pad = math.ceil(corridor_miles / narrowest_cell)
    row_offsets, column_offsets = np.meshgrid(
        np.arange(-row_pad, row_pad + 1), np.arange(-column_pad, column_pad + 1)
    )
    rows = cells[:, 1, None] + row_offsets.ravel()
    columns = cells[:, 0, None] + column_offsets.ravel()
    return np.unique(_encode(rows.ravel(), columns.ravel()))


def _assign(
    stations: FloatArray, samples: FloatArray, corridor_miles: float
) -> tuple[IntArray, FloatArray]:
    """For each station, its assigned sample index (-1 when outside the corridor) and offset."""
    sample_of = np.full(len(stations), -1, dtype=np.int64)
    offsets = np.full(len(stations), np.inf)
    east_scale = np.cos(np.radians(samples[:, 1])) * MILES_PER_DEGREE
    for start in range(0, len(stations), _CHUNK_SIZE):
        chunk = stations[start : start + _CHUNK_SIZE]
        east = (chunk[:, 0, None] - samples[:, 0]) * east_scale
        north = (chunk[:, 1, None] - samples[:, 1]) * MILES_PER_DEGREE
        distances = np.hypot(east, north)
        nearest = _nearest_in_first_run(distances, distances <= corridor_miles)
        found = nearest >= 0
        rows = np.flatnonzero(found)
        sample_of[start + rows] = nearest[found]
        offsets[start + rows] = distances[rows, nearest[found]]
    return sample_of, offsets


def _nearest_in_first_run(distances: FloatArray, inside: BoolArray) -> IntArray:
    """Per row: the closest column within the first contiguous run of inside columns, or -1."""
    columns = np.arange(inside.shape[1])
    from_first = columns >= inside.argmax(axis=1)[:, None]
    run_broken = np.cumsum(from_first & ~inside, axis=1) > 0
    first_run = inside & from_first & ~run_broken
    nearest = np.where(first_run, distances, np.inf).argmin(axis=1)
    return np.where(inside.any(axis=1), nearest, -1)


def _cheapest_per_position(candidates: list[Candidate]) -> list[Candidate]:
    best: dict[int, Candidate] = {}
    for candidate in candidates:
        current = best.get(candidate.position)
        if current is None or _price_order(candidate) < _price_order(current):
            best[candidate.position] = candidate
    return sorted(best.values(), key=lambda c: c.position)


def _price_order(candidate: Candidate) -> tuple[Decimal, int]:
    return candidate.station.price, candidate.station.id
