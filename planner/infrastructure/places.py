from planner.domain.models import Coordinate, Place
from planner.infrastructure.models import Place as PlaceRecord
from planner.infrastructure.normalize import lookup_keys


class DatabasePlaceLookup:
    """Offline geocoding of `name, state` against the loaded place table."""

    def find(self, name: str, state: str) -> Place | None:
        keys = lookup_keys(name)
        if not keys:
            return None
        records = {
            record.name_key: record
            for record in PlaceRecord.objects.filter(name_key__in=keys, state=state.strip().upper())
        }
        for key in keys:
            if record := records.get(key):
                return Place(
                    record.display_name, record.state, Coordinate(lat=record.lat, lng=record.lng)
                )
        return None
