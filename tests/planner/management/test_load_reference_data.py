import io
import shutil
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import CommandError, call_command

from planner.infrastructure.models import Place, Station
from planner.management.commands.load_reference_data import Command

pytestmark = pytest.mark.django_db

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "reference_data"


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    return Path(shutil.copytree(FIXTURES, tmp_path / "data"))


def run(*args: str) -> str:
    out = io.StringIO()
    call_command("load_reference_data", *args, stdout=out)
    return out.getvalue()


def test_strict_load_prints_a_summary(data_dir: Path) -> None:
    output = run("--strict", "--data-dir", str(data_dir))
    assert "Price list rows read: 9" in output
    assert "Rows outside the 50 states and DC: 1 (canada 1)" in output
    assert "Duplicate rows merged into their station: 2" in output
    assert "Stations geocoded: 6 (census 3, geonames 1, manual 2)" in output
    assert "Stations placed by a station override: 1" in output
    assert "Stations without a known location: 0" in output
    assert "Places stored: 8 (overrides 1, namesakes behind a more populous one 1)" in output
    assert "Stations stored: 6" in output
    assert Station.objects.count() == 6
    assert Place.objects.count() == 8


def test_strict_failure_prints_the_problems_and_fails(data_dir: Path) -> None:
    with (data_dir / "fuel-prices-for-be-assessment.csv").open("a", encoding="utf-8") as fuel:
        fuel.write("8,X,I-1,Atlantis,IL,1,3\n9,Y,I-1,Chicago,IL,1,free\n")
    out = io.StringIO()
    with pytest.raises(CommandError, match="1 rows were rejected; 1 stations have no known"):
        call_command("load_reference_data", "--strict", "--data-dir", str(data_dir), stdout=out)
    assert "line 12: invalid price" in out.getvalue()
    assert "8: Atlantis, IL" in out.getvalue()
    assert Station.objects.count() == 0


def test_lenient_load_stores_what_it_can(data_dir: Path) -> None:
    with (data_dir / "fuel-prices-for-be-assessment.csv").open("a", encoding="utf-8") as fuel:
        fuel.write("8,X,I-1,Atlantis,IL,1,3\n")
    output = run("--data-dir", str(data_dir))
    assert "Stations without a known location: 1" in output
    assert Station.objects.count() == 6


def test_unreadable_reference_data_is_a_command_error(data_dir: Path) -> None:
    (data_dir / "us_places.csv").unlink()
    with pytest.raises(CommandError, match=r"us_places\.csv"):
        run("--strict", "--data-dir", str(data_dir))


def test_defaults_to_the_committed_data_directory() -> None:
    parser = Command().create_parser("manage.py", "load_reference_data")
    assert parser.parse_args([]).data_dir == settings.DATA_DIR
