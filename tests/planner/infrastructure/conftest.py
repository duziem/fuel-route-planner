from dataclasses import replace
from pathlib import Path

import pytest

from planner.infrastructure.data_loading.loader import ReferenceFiles

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "reference_data"
FUEL_HEADER = "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"


@pytest.fixture
def fixture_files() -> ReferenceFiles:
    return ReferenceFiles.in_directory(FIXTURES)


@pytest.fixture
def fuel_csv(tmp_path: Path, fixture_files: ReferenceFiles) -> FuelCsv:
    return FuelCsv(tmp_path, fixture_files)


class FuelCsv:
    """Writes a price list with the given data rows and pairs it with the fixture places and
    no station overrides."""

    def __init__(self, directory: Path, base: ReferenceFiles) -> None:
        self._directory = directory
        self._base = base

    def __call__(self, *rows: str, header: str = FUEL_HEADER) -> ReferenceFiles:
        path = self._directory / "fuel.csv"
        path.write_text(header + "".join(f"{row}\n" for row in rows), encoding="utf-8")
        no_overrides = self._directory / "station_overrides.csv"
        no_overrides.write_text("id,lat,lng,source_note\n", encoding="utf-8")
        return replace(self._base, fuel_prices=path, station_overrides=no_overrides)
