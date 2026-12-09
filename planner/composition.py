"""Composition root: the only module that wires infrastructure adapters into the use cases."""

from functools import cache

from planner.application.ports import StationIndexSource
from planner.infrastructure.station_index import DatabaseStationIndexSource


@cache
def station_index_source() -> StationIndexSource:
    """The process-wide station index source; it builds the index once."""
    return DatabaseStationIndexSource()
