from planner.domain.regions import CANADIAN_PROVINCE_CODES, US_STATE_CODES, US_TERRITORY_CODES


def test_fifty_states_and_dc_without_territories() -> None:
    assert len(US_STATE_CODES) == 51
    assert "DC" in US_STATE_CODES
    assert {"PR", "GU", "VI", "AS", "MP"} == US_TERRITORY_CODES
    assert US_STATE_CODES.isdisjoint(US_TERRITORY_CODES)


def test_canadian_provinces_and_territories_never_overlap_us_states() -> None:
    assert len(CANADIAN_PROVINCE_CODES) == 13
    assert CANADIAN_PROVINCE_CODES.isdisjoint(US_STATE_CODES | US_TERRITORY_CODES)
