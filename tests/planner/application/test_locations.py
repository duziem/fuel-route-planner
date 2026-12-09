import pytest
from hypothesis import given
from hypothesis import strategies as st

from planner.application.deadline import Deadline
from planner.application.errors import (
    InvalidLocationError,
    UnsupportedLocationFormatError,
    UpstreamUnavailableError,
)
from planner.application.locations import LocationResolver, ResolvedLocation
from planner.application.plan_route import PlanTrace
from planner.domain.errors import DomainError, LocationNotFoundError, LocationOutsideUsaError
from planner.domain.models import Coordinate, Place

from .fakes import (
    CHICAGO,
    TEST_USA,
    CountingBudget,
    FakeGeocoder,
    FakePlaces,
    MemoryGeocodeCache,
)

WASHINGTON = Place("Washington", "DC", Coordinate(38.9072, -77.0369))
MEXICO_MO = Place("Mexico", "MO", Coordinate(39.1698, -91.8829))
ONTARIO_CA = Place("Ontario", "CA", Coordinate(34.0633, -117.6509))
CANADA_KY = Place("Canada", "KY", Coordinate(37.6012, -82.3207))
PLACES = FakePlaces(CHICAGO, WASHINGTON, MEXICO_MO, ONTARIO_CA, CANADA_KY)
WACKER = Place("233 S Wacker Dr, Chicago, IL, USA", "IL", Coordinate(41.8789, -87.6359))
WINNIPEG = Place("Winnipeg, ND, USA", "ND", Coordinate(49.8951, -97.1384))  # actually in Canada


class Setup:
    def __init__(
        self,
        geocoder: FakeGeocoder | None = None,
        cache: MemoryGeocodeCache | None = None,
        budget: CountingBudget | None = None,
    ) -> None:
        self.geocoder = geocoder
        self.cache = cache or MemoryGeocodeCache()
        self.budget = budget or CountingBudget()
        self.trace = PlanTrace()
        self.resolver = LocationResolver(PLACES, TEST_USA, geocoder, self.cache, self.budget)

    def resolve(self, query: str) -> ResolvedLocation:
        return self.resolver.resolve(query, "start", Deadline(5), self.trace)


@pytest.fixture
def offline() -> Setup:
    return Setup()


@pytest.fixture
def online() -> Setup:
    return Setup(FakeGeocoder({"233 S Wacker Dr, Chicago, IL": WACKER, "10001": WACKER}))


@pytest.mark.parametrize(
    ("query", "lat", "lng"),
    [
        ("41.8781,-87.6298", 41.8781, -87.6298),
        ("41.8781, -87.6298", 41.8781, -87.6298),
        ("  +41.8781 ,  -87.6298 ", 41.8781, -87.6298),
        ("41,-87", 41.0, -87.0),
        ("19.5, -155.5", 19.5, -155.5),
    ],
)
def test_coordinates_resolve_without_any_lookup(
    offline: Setup, query: str, lat: float, lng: float
) -> None:
    lookups = len(PLACES.lookups)
    resolved = offline.resolve(query)
    assert len(PLACES.lookups) == lookups
    assert resolved.location == Coordinate(lat, lng)
    assert resolved.resolved_by == "coordinates"
    assert resolved.label == f"{lat}, {lng}"
    assert resolved.query == query
    assert offline.trace.logical_calls == 0


@pytest.mark.parametrize(
    "query", ["91,-87", "-90.5,10", "41.8,-180.5", "999,999", "999,40", "-181,40", "40,999"]
)
def test_coordinates_out_of_range_are_a_bad_request(offline: Setup, query: str) -> None:
    with pytest.raises(InvalidLocationError) as caught:
        offline.resolve(query)
    assert caught.value.end == "start"
    assert "between" in str(caught.value)


@pytest.mark.parametrize("query", ["-87.6298,41.8781", "-118.2437, 34.0522"])
def test_swapped_coordinates_get_a_hint(offline: Setup, query: str) -> None:
    with pytest.raises(InvalidLocationError) as caught:
        offline.resolve(query)
    assert "lat,lng" in str(caught.value)
    assert "swapped" in str(caught.value)


@pytest.mark.parametrize("query", ["49.8951,-97.1384", "51.5,-0.12", "-33.9,151.2", "0,0"])
def test_coordinates_outside_the_usa_are_rejected(offline: Setup, query: str) -> None:
    with pytest.raises(LocationOutsideUsaError) as caught:
        offline.resolve(query)
    assert caught.value.end == "start"


@pytest.mark.parametrize(
    "query",
    [
        "Chicago, IL",
        "chicago,il",
        "  Chicago ,   IL ",
        "Chicago, Illinois",
        "Chicago, ILLINOIS",
        "Chicago, IL, USA",
        "Chicago, IL, U.S.A.",
        "Chicago, IL, US",
        "Chicago, IL, United States",
        "Chicago, IL, United States of America",
        "Chicago, IL 60601",
        "Chicago, IL 60601-1234",
        "Chicago, Illinois 60601",
        "Chicago, IL, 60601",
        "Chicago, IL 60601, USA",
        "Chicago,, IL",
    ],
)
def test_city_and_state_resolve_offline_with_no_external_call(online: Setup, query: str) -> None:
    resolved = online.resolve(query)
    assert resolved.location == CHICAGO.location
    assert resolved.label == "Chicago, IL"
    assert resolved.resolved_by == "gazetteer"
    assert resolved.query == query
    assert online.geocoder is not None
    assert online.geocoder.calls == []
    assert online.budget.used == 0
    assert online.trace.logical_calls == 0


@pytest.mark.parametrize("query", ["Washington, D.C.", "Washington, DC", "Washington, d.c."])
def test_washington_dc_resolves_offline(offline: Setup, query: str) -> None:
    assert offline.resolve(query).label == "Washington, DC"


@pytest.mark.parametrize(
    ("query", "place"),
    [("Mexico, MO", MEXICO_MO), ("Ontario, CA", ONTARIO_CA), ("Canada, KY", CANADA_KY)],
)
def test_us_towns_named_after_foreign_places_resolve_offline(
    offline: Setup, query: str, place: Place
) -> None:
    assert offline.resolve(query).location == place.location


@pytest.mark.parametrize(
    "query",
    [
        "San Juan, PR",
        "San Juan, Puerto Rico",
        "Hagatna, GU",
        "Charlotte Amalie, U.S. Virgin Islands",
        "Toronto, ON",
        "Toronto, Ontario",
        "Toronto, ON, Canada",
        "Montreal, Québec",
        "Vancouver, British Columbia",
        "Monterrey, Nuevo León",
        "Monterrey, Nuevo Leon, Mexico",
        "Tijuana, BCN",
        "Toronto, Canada",
        "Canada",
        "Mexico",
        "MEX",
    ],
)
@pytest.mark.parametrize("with_geocoder", [False, True])
def test_places_outside_the_usa_are_rejected_without_any_call(
    query: str, with_geocoder: bool
) -> None:
    setup = Setup(FakeGeocoder({query: CHICAGO}) if with_geocoder else None)
    lookups = len(PLACES.lookups)
    with pytest.raises(LocationOutsideUsaError):
        setup.resolve(query)
    assert len(PLACES.lookups) == lookups
    assert setup.geocoder is None or setup.geocoder.calls == []
    assert setup.budget.used == 0


@pytest.mark.parametrize("query", ["Durango", "Hidalgo", "Ontario", "Colima"])
def test_a_lone_region_name_is_left_to_the_geocoder(query: str) -> None:
    # Each is also a US town (Durango CO, Hidalgo TX, Ontario CA); the boundary check still
    # rejects an answer outside the USA.
    setup = Setup(FakeGeocoder({query: CHICAGO}))
    assert setup.resolve(query).resolved_by == "geocoder"


@pytest.mark.parametrize(
    "query", ["10001", "USA", "Springfield", "Chicago IL", "Chicago, Route 66 12345"]
)
def test_free_text_needs_a_geocoder(offline: Setup, query: str) -> None:
    with pytest.raises(UnsupportedLocationFormatError) as caught:
        offline.resolve(query)
    assert caught.value.end == "start"
    assert "City, ST" in str(caught.value)
    assert "lat,lng" in str(caught.value)


def test_free_text_goes_to_the_geocoder_once(online: Setup) -> None:
    resolved = online.resolve("10001")
    assert resolved.location == WACKER.location
    assert resolved.label == WACKER.name
    assert resolved.resolved_by == "geocoder"
    assert online.geocoder is not None
    assert online.geocoder.calls == [("10001", None)]
    assert online.budget.used == 1
    assert online.trace.logical_calls == 1


def test_an_address_ending_in_a_state_is_geocoded_within_that_state(online: Setup) -> None:
    online.resolve("233 S Wacker Dr, Chicago, IL")
    assert online.geocoder is not None
    assert online.geocoder.calls == [("233 S Wacker Dr, Chicago, IL", "IL")]


def test_the_geocoder_gets_the_text_with_spacing_folded(online: Setup) -> None:
    online.resolve("233 S  Wacker Dr,   Chicago, IL")
    assert online.geocoder is not None
    assert online.geocoder.calls == [("233 S Wacker Dr, Chicago, IL", "IL")]


def test_city_and_state_missing_offline_without_a_geocoder_is_not_found(offline: Setup) -> None:
    with pytest.raises(LocationNotFoundError) as caught:
        offline.resolve("Nowhereville, IL")
    assert caught.value.end == "start"


def test_city_and_state_missing_offline_falls_back_to_the_geocoder() -> None:
    setup = Setup(FakeGeocoder({"Wacker, IL": WACKER}))
    assert setup.resolve("Wacker, IL").resolved_by == "geocoder"
    assert setup.geocoder is not None
    assert setup.geocoder.calls == [("Wacker, IL", "IL")]


def test_geocoder_misses_are_cached_and_reported_for_the_end(online: Setup) -> None:
    for _ in range(2):
        with pytest.raises(LocationNotFoundError) as caught:
            online.resolve("Atlantis")
        assert caught.value.end == "start"
    assert online.geocoder is not None
    assert online.geocoder.calls == [("Atlantis", None)]
    assert online.budget.used == 1
    assert online.trace.logical_calls == 1


def test_geocoder_hits_are_cached(online: Setup) -> None:
    online.resolve("10001")
    online.trace = PlanTrace()
    again = online.resolve("10001")
    assert again.resolved_by == "geocoder"
    assert online.geocoder is not None
    assert len(online.geocoder.calls) == 1
    assert online.trace.logical_calls == 0


def test_an_exhausted_geocoding_budget_refuses_before_calling() -> None:
    setup = Setup(FakeGeocoder({"10001": WACKER}), budget=CountingBudget(limit=0))
    with pytest.raises(UpstreamUnavailableError):
        setup.resolve("10001")
    assert setup.geocoder is not None
    assert setup.geocoder.calls == []
    assert setup.trace.logical_calls == 0


def test_geocoder_failures_propagate_and_count_the_call() -> None:
    setup = Setup(FakeGeocoder(fail=UpstreamUnavailableError("pelias", retry_after=5)))
    with pytest.raises(UpstreamUnavailableError):
        setup.resolve("10001")
    assert setup.trace.logical_calls == 1
    assert setup.cache.places == {}


def test_a_geocoded_place_outside_the_usa_is_rejected() -> None:
    setup = Setup(FakeGeocoder({"Winnipeg": WINNIPEG}))
    with pytest.raises(LocationOutsideUsaError):
        setup.resolve("Winnipeg")
    assert setup.trace.logical_calls == 1


def test_the_finish_end_is_named_in_errors() -> None:
    resolver = LocationResolver(PLACES, TEST_USA, None, MemoryGeocodeCache(), CountingBudget())
    with pytest.raises(LocationOutsideUsaError) as caught:
        resolver.resolve("Toronto, ON", "finish", Deadline(5), PlanTrace())
    assert caught.value.end == "finish"


@pytest.mark.parametrize("query", [",", ",,", " , ", ",,,"])
@pytest.mark.parametrize("with_geocoder", [False, True])
def test_only_separators_is_a_bad_request(query: str, with_geocoder: bool) -> None:
    setup = Setup(FakeGeocoder() if with_geocoder else None)
    with pytest.raises(InvalidLocationError) as caught:
        setup.resolve(query)
    assert caught.value.end == "start"
    assert setup.budget.used == 0


_EXPECTED = (DomainError, InvalidLocationError, UnsupportedLocationFormatError)
_PIECES = st.sampled_from([*",.- 0123456789e", "Chicago", "IL", "Mexico", "USA", "60601", "nan"])
_LOCATION_TEXT = st.lists(_PIECES, max_size=12).map("".join) | st.text(max_size=40)


@given(query=_LOCATION_TEXT, with_geocoder=st.booleans())
def test_any_text_resolves_or_fails_with_a_location_error(query: str, with_geocoder: bool) -> None:
    setup = Setup(FakeGeocoder() if with_geocoder else None)
    try:
        resolved = setup.resolve(query)
    except _EXPECTED:
        return
    assert TEST_USA.contains(resolved.location)


@pytest.mark.parametrize(
    "query",
    [
        "40.0,-100.0,",
        "40.0 -100.0",
        "40,\u2212100",
        "40.1234567890123456,-100",
        "\uff14\uff10,-100",
    ],
)
def test_near_miss_coordinates_are_a_bad_request_without_a_geocode(query: str) -> None:
    setup = Setup(FakeGeocoder())
    with pytest.raises(InvalidLocationError, match="lat,lng") as caught:
        setup.resolve(query)
    assert caught.value.end == "start"
    assert setup.budget.used == 0


@pytest.mark.parametrize("query", ["10001-1234", "60601, 60602"])
def test_number_text_that_is_not_a_coordinate_pair_goes_to_the_geocoder(
    online: Setup, query: str
) -> None:
    with pytest.raises(LocationNotFoundError):
        online.resolve(query)
    assert online.budget.used == 1
