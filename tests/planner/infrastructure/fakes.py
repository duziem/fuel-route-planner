"""Fake transport for upstream client and adapter tests: scripted responses, no network."""

import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from planner.infrastructure.upstream import TransportError, UpstreamRequest


@dataclass
class FakeResponse:
    status: int = 200
    chunks: Iterable[bytes] = (b"{}",)
    headers: dict[str, str] = field(default_factory=dict)
    chunk_delay: float = 0.0  # seconds to wait before each chunk
    closed: threading.Event = field(default_factory=threading.Event)

    def __post_init__(self) -> None:
        self._chunks = iter(self.chunks)

    def header(self, name: str) -> str | None:
        return {key.lower(): value for key, value in self.headers.items()}.get(name.lower())

    def read_chunk(self) -> bytes:
        if self.chunk_delay:
            time.sleep(self.chunk_delay)
        return next(self._chunks, b"")

    def close(self) -> None:
        self.closed.set()


Outcome = FakeResponse | TransportError | Callable[[], FakeResponse]


class FakeTransport:
    """Answers each send with the next scripted outcome and records what was sent."""

    def __init__(self, *outcomes: Outcome) -> None:
        self._outcomes = list(outcomes)
        self.requests: list[UpstreamRequest] = []
        self.timeouts: list[tuple[float, float]] = []

    def send(self, request: UpstreamRequest, timeout: tuple[float, float]) -> FakeResponse:
        self.requests.append(request)
        self.timeouts.append(timeout)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, TransportError):
            raise outcome
        if callable(outcome):
            return outcome()
        return outcome


def json_response(body: bytes | str, status: int = 200, **headers: str) -> FakeResponse:
    data = body.encode() if isinstance(body, str) else body
    return FakeResponse(status=status, chunks=(data,), headers=headers)


def hang(seconds: float) -> Callable[[], FakeResponse]:
    """A send that blocks before any response arrives."""

    def send() -> FakeResponse:
        time.sleep(seconds)
        return FakeResponse()

    return send
