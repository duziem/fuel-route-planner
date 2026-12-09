from collections.abc import Iterator

import pytest
from hypothesis import settings

from planner import composition

settings.register_profile("ci", derandomize=True, deadline=None, max_examples=200, database=None)
settings.load_profile("ci")


_PROCESS_WIDE = (
    composition.station_index_source,
    composition.routing_provider,
    composition.geocoder,
    composition.plan_cache,
    composition.geocode_cache,
    composition.directions_budget,
    composition.geocode_budget,
    composition.usa_boundary,
    composition.location_resolver,
    composition.plan_route,
)


@pytest.fixture(autouse=True)
def fresh_composition() -> Iterator[None]:
    """Each test starts with a process that has built nothing yet (no station index, and
    adapters that read the current settings)."""
    for factory in _PROCESS_WIDE:
        factory.cache_clear()
    yield
    for factory in _PROCESS_WIDE:
        factory.cache_clear()
