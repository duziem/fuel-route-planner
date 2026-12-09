import csv
import io
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path


class ReferenceDataError(Exception):
    """A reference data file is missing, unreadable or malformed."""


@dataclass(frozen=True, slots=True)
class CsvRow:
    line: int
    values: dict[str, str] | None  # None when the row has the wrong number of columns


def read_csv(path: Path, required: Sequence[str]) -> list[CsvRow]:
    """Rows of a UTF-8 CSV file (a byte order mark is allowed), keyed by trimmed header names."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as error:
        raise ReferenceDataError(f"Cannot read {path}: {error.strerror}.") from error
    except UnicodeDecodeError as error:
        raise ReferenceDataError(f"{path} is not valid UTF-8.") from error
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = [name.strip() for name in next(reader, [])]
        missing = [name for name in required if name not in header]
        if missing:
            raise ReferenceDataError(f"{path} is missing the columns: {', '.join(missing)}.")
        return [
            CsvRow(reader.line_num, dict(zip(header, values, strict=True)))
            if len(values) == len(header)
            else CsvRow(reader.line_num, None)
            for values in reader
            if values
        ]
    except csv.Error as error:
        # The reader has already counted the line it failed on.
        raise ReferenceDataError(f"{path.name} line {reader.line_num}: {error}.") from error


def row_values(path: Path, row: CsvRow, columns: Sequence[str]) -> dict[str, str]:
    if row.values is None:
        raise row_error(path, row, "wrong number of columns")
    return {column: row.values[column] for column in columns}


def row_error(path: Path, row: CsvRow, message: str) -> ReferenceDataError:
    return ReferenceDataError(f"{path.name} line {row.line}: {message.rstrip('.')}.")
