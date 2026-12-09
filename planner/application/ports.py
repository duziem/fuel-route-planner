"""Interfaces the use cases depend on; infrastructure provides the implementations."""

from dataclasses import dataclass
from typing import Protocol

from planner.domain.corridor import StationIndex
from planner.domain.models import Place


class PlaceLookup(Protocol):
    def find(self, name: str, state: str) -> Place | None:
        """The place a typed name refers to in a state (two-letter code), if known offline."""


@dataclass(frozen=True, slots=True)
class StationDataset:
    index: StationIndex
    checksum: str  # identifies the loaded stations; changes whenever any station changes

    @property
    def station_count(self) -> int:
        return len(self.index)


class StationIndexSource(Protocol):
    def get(self) -> StationDataset:
        """The loaded stations. Raises ServiceNotReadyError while none are available."""
