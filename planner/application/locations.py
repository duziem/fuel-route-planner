"""Turning what a user typed into a location inside the USA.

Accepted forms, tried in order: `lat,lng`; `City, ST` or `City, State Name` (offline, from the
place list); anything else goes to the fallback geocoder when one is configured. A trailing
country (`USA`) and a ZIP after the state are ignored, and text naming a place outside the USA
(a territory, a Canadian province, a Mexican state, Canada or Mexico) is refused before any
lookup.
"""

import re
from dataclasses import dataclass
from typing import Literal, Protocol

from planner.application.deadline import Deadline
from planner.application.errors import InvalidLocationError, UnsupportedLocationFormatError
from planner.application.ports import GeocodeCache, Geocoder, PlaceLookup, UpstreamBudget
from planner.domain.boundary import Boundary
from planner.domain.errors import Endpoint, LocationNotFoundError, LocationOutsideUsaError
from planner.domain.geo import MAX_LATITUDE, MAX_LONGITUDE
from planner.domain.models import Coordinate, Place
from planner.domain.regions import (
    CANADIAN_PROVINCE_CODES,
    CANADIAN_PROVINCE_NAMES,
    FOREIGN_COUNTRY_NAMES,
    MEXICAN_STATE_CODES,
    MEXICAN_STATE_NAMES,
    US_STATE_CODES,
    US_STATE_NAMES,
    US_TERRITORY_CODES,
    US_TERRITORY_NAMES,
    fold_region,
)

ResolvedBy = Literal["coordinates", "gazetteer", "geocoder"]

# ASCII digits only: Python's \d also matches other scripts' digits, which float() accepts.
_NUMBER = r"([+-]?)\s*([0-9]{1,3}(?:\.[0-9]{1,15})?)"
_COORDINATES = re.compile(rf"{_NUMBER}\s*,\s*{_NUMBER}", re.ASCII)
# Two numbers that miss the strict form (a stray comma, a space, a Unicode minus or digit, too
# many decimals) were meant as coordinates; geocoding them would only spend a call.
_LOOSE_NUMBER = r"[-+\u2212]?\s*\d{1,3}(?:\.\d+)?"
_LOOSE_COORDINATES = re.compile(rf",?{_LOOSE_NUMBER}\s*[\s,]\s*{_LOOSE_NUMBER}\s*,?")
_ZIP = r"[0-9]{5}(?:-[0-9]{4})?"
_STATE_THEN_ZIP = re.compile(rf"(.+?)\s+{_ZIP}", re.ASCII)
_BARE_ZIP = re.compile(_ZIP, re.ASCII)
_COUNTRY_SUFFIXES = frozenset({"us", "usa", "united states", "united states of america"})
_STATE_CODE_LENGTH = 2
_CITY_AND_STATE = 2
_CITY_STATE_AND_ZIP = 3
_OUTSIDE_USA = (
    {code.lower() for code in US_TERRITORY_CODES | CANADIAN_PROVINCE_CODES}
    | US_TERRITORY_NAMES
    | CANADIAN_PROVINCE_NAMES
    | MEXICAN_STATE_NAMES
    | MEXICAN_STATE_CODES
    | FOREIGN_COUNTRY_NAMES
)


class Trace(Protocol):
    """Where the resolver records each external call it makes."""

    logical_calls: int


@dataclass(frozen=True, slots=True)
class ResolvedLocation:
    query: str  # as the user typed it
    label: str  # what it was understood as
    location: Coordinate
    resolved_by: ResolvedBy


@dataclass(frozen=True, slots=True)
class _CityState:
    name: str
    state: str


@dataclass(frozen=True, slots=True)
class _FreeText:
    state: str | None  # a state the user typed, which a geocoded result must match


class LocationResolver:
    def __init__(
        self,
        places: PlaceLookup,
        usa: Boundary,
        geocoder: Geocoder | None,
        geocode_cache: GeocodeCache,
        geocode_budget: UpstreamBudget,
    ) -> None:
        self._places = places
        self._usa = usa
        self._geocoder = geocoder
        self._cache = geocode_cache
        self._budget = geocode_budget

    def resolve(
        self, query: str, end: Endpoint, deadline: Deadline, trace: Trace
    ) -> ResolvedLocation:
        text = " ".join(query.split())
        if match := _COORDINATES.fullmatch(text):
            point = self._coordinates(match, end)
            return ResolvedLocation(query, f"{point.lat}, {point.lng}", point, "coordinates")
        if _LOOSE_COORDINATES.fullmatch(text):
            raise InvalidLocationError(
                end,
                f"The {end} coordinates must be lat,lng in ASCII digits, e.g. 41.8781,-87.6298.",
            )
        parsed = _parse_text(text, end)
        resolved_by: ResolvedBy = "gazetteer"
        place = None
        if isinstance(parsed, _CityState):
            place = self._places.find(parsed.name, parsed.state)
            label = f"{place.name}, {place.state}" if place else ""
        if place is None:
            place = self._geocode(text, parsed, end, deadline, trace)
            resolved_by, label = "geocoder", place.name
        if not self._usa.contains(place.location):
            raise LocationOutsideUsaError(end)
        return ResolvedLocation(query, label, place.location, resolved_by)

    def _coordinates(self, match: re.Match[str], end: Endpoint) -> Coordinate:
        first = float(match[1] + match[2])
        second = float(match[3] + match[4])
        in_range = abs(first) <= MAX_LATITUDE and abs(second) <= MAX_LONGITUDE
        if in_range and self._usa.contains(point := Coordinate(first, second)):
            return point
        swapped_in_range = abs(second) <= MAX_LATITUDE and abs(first) <= MAX_LONGITUDE
        if swapped_in_range and self._usa.contains(Coordinate(second, first)):
            raise InvalidLocationError(
                end,
                f"The {end} coordinates look swapped: give them as lat,lng "
                f"('{match[3]}{match[4]},{match[1]}{match[2]}').",
            )
        if not in_range:
            raise InvalidLocationError(
                end,
                f"The {end} must be lat,lng with a latitude between -90 and 90 and a longitude "
                "between -180 and 180.",
            )
        raise LocationOutsideUsaError(end)

    def _geocode(
        self,
        text: str,
        parsed: _CityState | _FreeText,
        end: Endpoint,
        deadline: Deadline,
        trace: Trace,
    ) -> Place:
        if self._geocoder is None:
            if isinstance(parsed, _CityState):
                raise LocationNotFoundError(end)
            raise UnsupportedLocationFormatError(end)
        try:
            if cached := self._cache.get(text, parsed.state):
                return cached
            self._budget.acquire()
            trace.logical_calls += 1
            try:
                place = self._geocoder.geocode(text, parsed.state, deadline)
            except LocationNotFoundError:
                self._cache.store_miss(text, parsed.state)
                raise
        except LocationNotFoundError:
            raise LocationNotFoundError(end) from None
        self._cache.store(text, parsed.state, place)
        return place


def _parse_text(text: str, end: Endpoint) -> _CityState | _FreeText:
    parts = [part.strip() for part in text.split(",") if part.strip()]
    if not parts:
        raise InvalidLocationError(end, f"The {end} has no place name.")
    parts = _without_suffixes(parts)
    last = fold_region(parts[-1])
    if last in FOREIGN_COUNTRY_NAMES or (len(parts) > 1 and last in _OUTSIDE_USA):
        raise LocationOutsideUsaError(end)
    state = _state_code(parts[-1]) if len(parts) > 1 else None
    if state is not None and len(parts) == _CITY_AND_STATE:
        return _CityState(parts[0], state)
    return _FreeText(state)


def _without_suffixes(parts: list[str]) -> list[str]:
    """Drops a trailing country after other parts, and a ZIP that follows a state."""
    if len(parts) > 1 and fold_region(parts[-1]) in _COUNTRY_SUFFIXES:
        parts = parts[:-1]
    if len(parts) > 1 and (match := _STATE_THEN_ZIP.fullmatch(parts[-1])):
        if _state_code(match[1]):
            parts = [*parts[:-1], match[1]]
    elif (
        len(parts) >= _CITY_STATE_AND_ZIP
        and _BARE_ZIP.fullmatch(parts[-1])
        and _state_code(parts[-2])
    ):
        parts = parts[:-1]
    return parts


def _state_code(text: str) -> str | None:
    folded = fold_region(text)
    if len(folded) == _STATE_CODE_LENGTH and folded.upper() in US_STATE_CODES:
        return folded.upper()
    return US_STATE_NAMES.get(folded)
