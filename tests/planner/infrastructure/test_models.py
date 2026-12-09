from decimal import Decimal

from planner.infrastructure.models import GeocodeSource, Place, Station


def test_records_read_well_in_logs_and_the_shell() -> None:
    place = Place(name_key="saintlouis", state="MO", display_name="St. Louis", lat=0, lng=0)
    station = Station(id=7, name="PILOT #7", price=Decimal(3), geocode_source=GeocodeSource.CENSUS)
    assert str(place) == "St. Louis, MO"
    assert str(station) == "PILOT #7 (7)"
