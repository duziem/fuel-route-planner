"""The in-memory station index, built from the database once per process."""

import hashlib
import logging
import threading

from django.db import DatabaseError

from planner.application.errors import ServiceNotReadyError
from planner.application.ports import StationDataset
from planner.domain.corridor import StationIndex
from planner.domain.models import Coordinate, Station
from planner.infrastructure.models import Station as StationRecord

logger = logging.getLogger(__name__)

_CHECKSUM_LENGTH = 16


class DatabaseStationIndexSource:
    """Builds the index on first use and keeps it for the life of the process.

    An empty or unreadable table is never cached, so loading data and calling again recovers
    without a restart. A reload of data that was already indexed needs a restart.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._dataset: StationDataset | None = None

    def get(self) -> StationDataset:
        if self._dataset is None:
            with self._lock:
                if self._dataset is None:
                    self._dataset = _build()
        return self._dataset


def _build() -> StationDataset:
    try:
        records = list(StationRecord.objects.order_by("id"))
    except DatabaseError as error:
        logger.warning("event=station_index_unavailable error=%r", str(error))
        raise ServiceNotReadyError from error
    if not records:
        raise ServiceNotReadyError
    stations = [
        Station(
            id=record.id,
            name=record.name,
            address=record.address,
            city=record.city,
            state=record.state,
            location=Coordinate(lat=record.lat, lng=record.lng),
            price=record.price,
        )
        for record in records
    ]
    return StationDataset(StationIndex(stations), _checksum(stations))


def _checksum(stations: list[Station]) -> str:
    digest = hashlib.sha256()
    for s in stations:
        fields = (s.id, s.name, s.address, s.city, s.state, s.location.lat, s.location.lng)
        line = "\x1f".join(map(repr, fields)) + "\x1f" + format(s.price.normalize(), "f")
        digest.update(line.encode() + b"\n")
    return digest.hexdigest()[:_CHECKSUM_LENGTH]
