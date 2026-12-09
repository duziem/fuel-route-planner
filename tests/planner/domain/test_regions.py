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
)


def test_fifty_states_and_dc_without_territories() -> None:
    assert len(US_STATE_CODES) == 51
    assert "DC" in US_STATE_CODES
    assert {"PR", "GU", "VI", "AS", "MP"} == US_TERRITORY_CODES
    assert US_STATE_CODES.isdisjoint(US_TERRITORY_CODES)


def test_canadian_provinces_and_territories_never_overlap_us_states() -> None:
    assert len(CANADIAN_PROVINCE_CODES) == 13
    assert CANADIAN_PROVINCE_CODES.isdisjoint(US_STATE_CODES | US_TERRITORY_CODES)


def test_every_state_and_dc_has_its_name() -> None:
    assert set(US_STATE_NAMES.values()) == US_STATE_CODES
    assert US_STATE_NAMES["new hampshire"] == "NH"
    assert US_STATE_NAMES["district of columbia"] == "DC"


def test_names_outside_the_usa_never_collide_with_a_state() -> None:
    outside = (
        CANADIAN_PROVINCE_NAMES
        | US_TERRITORY_NAMES
        | MEXICAN_STATE_NAMES
        | MEXICAN_STATE_CODES
        | FOREIGN_COUNTRY_NAMES
    )
    assert outside.isdisjoint(US_STATE_NAMES)
    assert outside.isdisjoint(code.lower() for code in US_STATE_CODES)
    # Mexican states are only matched by name or three-letter code, never two letters (CO, MI).
    assert all(len(code) == 3 for code in MEXICAN_STATE_CODES)
    assert len(MEXICAN_STATE_CODES) == 32


def test_region_names_are_stored_folded() -> None:
    names = (
        US_STATE_NAMES.keys()
        | CANADIAN_PROVINCE_NAMES
        | US_TERRITORY_NAMES
        | MEXICAN_STATE_NAMES
        | MEXICAN_STATE_CODES
        | FOREIGN_COUNTRY_NAMES
    )
    assert all(name == name.casefold() and name.isascii() for name in names)
