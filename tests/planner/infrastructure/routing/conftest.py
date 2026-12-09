from collections.abc import Callable
from pathlib import Path

from planner.infrastructure.upstream import UpstreamClient
from tests.planner.infrastructure.fakes import FakeTransport

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
API_KEY = "ors-key-0123456789-do-not-leak"


def fixture_bytes(path: str) -> bytes:
    return (FIXTURES / path).read_bytes()


def instant_client(service: str) -> Callable[[FakeTransport], UpstreamClient]:
    def build(transport: FakeTransport) -> UpstreamClient:
        return UpstreamClient(service, transport, sleep=lambda _: None)

    return build
