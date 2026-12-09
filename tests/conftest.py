from collections.abc import Iterator

import pytest
from hypothesis import settings

from planner.composition import station_index_source

settings.register_profile("ci", derandomize=True, deadline=None, max_examples=200, database=None)
settings.load_profile("ci")


@pytest.fixture(autouse=True)
def fresh_station_index() -> Iterator[None]:
    """Each test starts with a process that has not built its station index yet."""
    station_index_source.cache_clear()
    yield
    station_index_source.cache_clear()
