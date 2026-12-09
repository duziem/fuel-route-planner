from argparse import ArgumentParser
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from planner.infrastructure.data_loading.files import ReferenceDataError
from planner.infrastructure.data_loading.loader import (
    LoadRefusedError,
    LoadReport,
    ReferenceFiles,
    load_reference_data,
)


class Command(BaseCommand):
    help = (
        "Replace the stored places and fuel stations with the reference data files. "
        "Running servers keep their station index until they restart."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--strict",
            action="store_true",
            help=(
                "Fail without writing if any row is rejected, any station cannot be located, or "
                "a station's shared place name is not settled by its racks."
            ),
        )
        parser.add_argument(
            "--data-dir",
            type=Path,
            default=settings.DATA_DIR,
            help=(
                "Directory holding the price list, us_places.csv, place_overrides.csv and "
                "station_overrides.csv."
            ),
        )

    def handle(self, *args: Any, strict: bool, data_dir: Path, **options: Any) -> None:
        try:
            report = load_reference_data(ReferenceFiles.in_directory(data_dir), strict=strict)
        except LoadRefusedError as error:
            self._print(error.report)
            raise CommandError(str(error)) from error
        except ReferenceDataError as error:
            raise CommandError(str(error)) from error
        self._print(report)

    def _print(self, report: LoadReport) -> None:
        self.stdout.write("\n".join(report.summary()))
