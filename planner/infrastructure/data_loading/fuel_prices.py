"""The OPIS price list: validated rows, US stations only, one station per OPIS id."""

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from decimal import Decimal
from enum import StrEnum
from pathlib import Path

from planner.domain.regions import CANADIAN_PROVINCE_CODES, US_STATE_CODES, US_TERRITORY_CODES
from planner.infrastructure.data_loading.files import CsvRow, read_csv

ID_COLUMN = "OPIS Truckstop ID"
NAME_COLUMN = "Truckstop Name"
ADDRESS_COLUMN = "Address"
CITY_COLUMN = "City"
STATE_COLUMN = "State"
RACK_COLUMN = "Rack ID"
PRICE_COLUMN = "Retail Price"
FUEL_COLUMNS = (
    ID_COLUMN,
    NAME_COLUMN,
    ADDRESS_COLUMN,
    CITY_COLUMN,
    STATE_COLUMN,
    RACK_COLUMN,
    PRICE_COLUMN,
)

# Prices outside this range are data errors, not real diesel prices.
MAX_PRICE = Decimal(20)
# The database keeps 8 decimal places; more would be rounded silently.
PRICE_DECIMAL_PLACES = 8
_PRICE = re.compile(r"[0-9]+(\.[0-9]+)?")
_ID = re.compile(r"[0-9]+")
_MAX_ID = 2**31 - 1
MAX_TEXT_LENGTH = 255


class RejectionReason(StrEnum):
    WRONG_COLUMN_COUNT = "wrong number of columns"
    VALUE_TOO_LONG = "value too long"
    CONTROL_CHARACTER = "control character"
    INVALID_ID = "invalid id"
    MISSING_NAME = "missing name"
    MISSING_CITY = "missing city"
    UNKNOWN_STATE = "unknown state"
    INVALID_PRICE = "invalid price"
    CONFLICTING_DUPLICATE = "duplicate id with a different location"


@dataclass(frozen=True, slots=True)
class StationRow:
    line: int
    id: int
    name: str
    address: str
    city: str
    state: str
    rack: str  # OPIS rack (fuel terminal market); stations on one rack are in one region
    price: Decimal


@dataclass(frozen=True, slots=True)
class Rejection:
    line: int
    reason: RejectionReason


@dataclass
class PriceList:
    rows_read: int = 0
    stations: list[StationRow] = field(default_factory=list)  # one per id, sorted by id
    rejected: list[Rejection] = field(default_factory=list)
    outside_usa: Counter[str] = field(default_factory=Counter)
    duplicate_rows_merged: int = 0


class _RejectedError(Exception):
    def __init__(self, reason: RejectionReason) -> None:
        super().__init__(reason)
        self.reason = reason


def read_price_list(path: Path) -> PriceList:
    result = PriceList()
    by_id: defaultdict[int, list[StationRow]] = defaultdict(list)
    for row in read_csv(path, FUEL_COLUMNS):
        result.rows_read += 1
        try:
            station = _station(row)
        except _RejectedError as rejection:
            result.rejected.append(Rejection(row.line, rejection.reason))
            continue
        if station.state in US_STATE_CODES:
            by_id[station.id].append(station)
        elif station.state in CANADIAN_PROVINCE_CODES:
            result.outside_usa["canada"] += 1
        else:
            result.outside_usa["territory"] += 1
    for rows in by_id.values():
        if len({(row.address, row.city, row.state) for row in rows}) > 1:
            reason = RejectionReason.CONFLICTING_DUPLICATE
            result.rejected.extend(Rejection(row.line, reason) for row in rows)
            continue
        result.stations.append(_merged(rows))
        result.duplicate_rows_merged += len(rows) - 1
    result.stations.sort(key=lambda station: station.id)
    result.rejected.sort(key=lambda rejection: rejection.line)
    return result


def _station(row: CsvRow) -> StationRow:
    if row.values is None:
        raise _RejectedError(RejectionReason.WRONG_COLUMN_COUNT)
    text = {column: " ".join(row.values[column].split()) for column in FUEL_COLUMNS}
    if any(len(value) > MAX_TEXT_LENGTH for value in text.values()):
        raise _RejectedError(RejectionReason.VALUE_TOO_LONG)
    if any(unicodedata.category(char) == "Cc" for value in text.values() for char in value):
        raise _RejectedError(RejectionReason.CONTROL_CHARACTER)
    if not _ID.fullmatch(text[ID_COLUMN]) or not 0 < int(text[ID_COLUMN]) <= _MAX_ID:
        raise _RejectedError(RejectionReason.INVALID_ID)
    if not text[NAME_COLUMN]:
        raise _RejectedError(RejectionReason.MISSING_NAME)
    if not text[CITY_COLUMN]:
        raise _RejectedError(RejectionReason.MISSING_CITY)
    state = text[STATE_COLUMN].upper()
    if state not in US_STATE_CODES | CANADIAN_PROVINCE_CODES | US_TERRITORY_CODES:
        raise _RejectedError(RejectionReason.UNKNOWN_STATE)
    return StationRow(
        row.line,
        int(text[ID_COLUMN]),
        text[NAME_COLUMN],
        text[ADDRESS_COLUMN],
        text[CITY_COLUMN],
        state,
        text[RACK_COLUMN],
        _price(text[PRICE_COLUMN]),
    )


def _price(text: str) -> Decimal:
    # Plain decimal notation only: rejects exponents, signs, NaN and infinities up front.
    if not _PRICE.fullmatch(text) or len(text.partition(".")[2]) > PRICE_DECIMAL_PLACES:
        raise _RejectedError(RejectionReason.INVALID_PRICE)
    price = Decimal(text)
    if not 0 < price <= MAX_PRICE:
        raise _RejectedError(RejectionReason.INVALID_PRICE)
    return price


def _merged(rows: list[StationRow]) -> StationRow:
    """The station's lowest price (the cheapest a driver can get) under its most frequent
    name; ties go to the longest name, then alphabetical order."""
    names = Counter(row.name for row in rows)
    name = min(names, key=lambda candidate: (-names[candidate], -len(candidate), candidate))
    cheapest = min(rows, key=lambda row: row.price)
    first = rows[0]
    return replace(first, name=name, price=cheapest.price)
