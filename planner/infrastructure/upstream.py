"""HTTP calls to the routing and geocoding providers.

Every call is bounded by the request's Deadline: the exchange runs in a worker thread that the
caller stops waiting for when the deadline passes, so neither a server that stalls before or
after its headers nor one that trickles its body can hold the request past the deadline.
Bodies are read in small pieces and capped in size.
"""

import json
import logging
import math
import random
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from concurrent import futures
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import NoReturn, Protocol
from urllib.parse import urlsplit

import requests
import urllib3.exceptions

from planner.application.deadline import Deadline
from planner.application.errors import (
    UpstreamError,
    UpstreamTimeoutError,
    UpstreamUnavailableError,
)

logger = logging.getLogger(__name__)

CONNECT_TIMEOUT_SECONDS = 3.0
READ_TIMEOUT_SECONDS = 8.0
# A cross-country route is ~0.5-0.8 MB of GeoJSON; the route point cap is reached well below this.
MAX_BODY_BYTES = 8 * 1024 * 1024
_CHUNK_BYTES = 64 * 1024
_MAX_INT_DIGITS = 20
_MAX_HEADER_DIGITS = 10
_INVALID_HEADER = "invalid request header"
_MAX_ATTEMPTS = 2
_RETRY_STATUSES = frozenset({502, 503, 504})
_RETRY_PAUSE_SECONDS = (0.1, 0.4)
# A retry is only worth making when this much time is left after the pause.
_MIN_RETRY_WINDOW_SECONDS = 1.0
_HTTP_SUCCESS = range(200, 300)
_REJECTED = frozenset({401, 403})
_RATE_LIMITED = 429


@dataclass
class AttemptCount:
    count: int = 0


_attempts: ContextVar[AttemptCount | None] = ContextVar("upstream_attempts", default=None)


@contextmanager
def counting_attempts() -> Iterator[AttemptCount]:
    """Counts the HTTP attempts, retries included, that this thread makes inside the block."""
    attempts = AttemptCount()
    token = _attempts.set(attempts)
    try:
        yield attempts
    finally:
        _attempts.reset(token)


@dataclass(frozen=True, slots=True)
class UpstreamRequest:
    method: str
    url: str
    params: Mapping[str, str] | None = None
    json: object = None
    # Hidden from repr because it carries the provider key.
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)


class TransportError(Exception):
    """A network failure. `retryable` marks failures where the request did not reach the
    server or the server dropped it, so a second attempt is safe and may succeed."""

    def __init__(self, message: str, *, timed_out: bool, retryable: bool) -> None:
        super().__init__(message)
        self.timed_out = timed_out
        self.retryable = retryable


class TransportResponse(Protocol):
    status: int

    def header(self, name: str) -> str | None: ...

    def read_chunk(self) -> bytes:
        """The next piece of the decoded body, b"" at the end. Waits for at most one read."""
        ...

    def close(self) -> None: ...


class Transport(Protocol):
    def send(self, request: UpstreamRequest, timeout: tuple[float, float]) -> TransportResponse:
        """Send the request and return once the status and headers are in. Raises
        TransportError."""
        ...


@dataclass(frozen=True, slots=True)
class UpstreamResponse:
    status: int
    body: bytes
    retry_after: int | None


class UpstreamClient:
    """Sends requests for one service with the deadline, retry and size rules above."""

    def __init__(
        self,
        service: str,
        transport: Transport,
        *,
        max_body_bytes: int = MAX_BODY_BYTES,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self.service = service
        self._transport = transport
        self._max_body_bytes = max_body_bytes
        self._sleep = sleep
        self._jitter = jitter

    def send(self, request: UpstreamRequest, deadline: Deadline) -> UpstreamResponse:
        attempt = 1
        while True:
            try:
                response = self._attempt(request, deadline, attempt)
            except TransportError as error:
                if error.retryable and self._pause_before_retry(attempt, deadline):
                    attempt += 1
                    continue
                failure = UpstreamTimeoutError if error.timed_out else UpstreamError
                raise failure(self.service) from error
            if response.status in _RETRY_STATUSES and self._pause_before_retry(attempt, deadline):
                attempt += 1
                continue
            return response

    def _pause_before_retry(self, attempt: int, deadline: Deadline) -> bool:
        if attempt >= _MAX_ATTEMPTS:
            return False
        pause = self._jitter(*_RETRY_PAUSE_SECONDS)
        if deadline.remaining() < pause + _MIN_RETRY_WINDOW_SECONDS:
            return False
        self._sleep(pause)
        return True

    def _attempt(
        self, request: UpstreamRequest, deadline: Deadline, attempt: int
    ) -> UpstreamResponse:
        remaining = deadline.remaining()
        if remaining <= 0:
            raise UpstreamTimeoutError(self.service)
        if attempts := _attempts.get():
            attempts.count += 1
        timeout = (min(CONNECT_TIMEOUT_SECONDS, remaining), min(READ_TIMEOUT_SECONDS, remaining))
        outcome: futures.Future[UpstreamResponse] = futures.Future()
        stop = threading.Event()
        worker = threading.Thread(
            target=self._exchange,
            args=(request, timeout, deadline, stop, outcome),
            name=f"upstream-{self.service}",
            daemon=True,
        )
        started = time.monotonic()
        worker.start()
        done, _ = futures.wait([outcome], timeout=deadline.remaining())
        elapsed_ms = round((time.monotonic() - started) * 1000)
        if not done:
            stop.set()
            self._log(attempt, "deadline", elapsed_ms)
            raise UpstreamTimeoutError(self.service)
        try:
            response = outcome.result()
        except TransportError as error:
            self._log(attempt, "timeout" if error.timed_out else "network_error", elapsed_ms)
            raise
        except UpstreamError, UpstreamTimeoutError:
            self._log(attempt, "unusable_body", elapsed_ms)
            raise
        self._log(attempt, f"status={response.status} bytes={len(response.body)}", elapsed_ms)
        return response

    def _exchange(
        self,
        request: UpstreamRequest,
        timeout: tuple[float, float],
        deadline: Deadline,
        stop: threading.Event,
        outcome: futures.Future[UpstreamResponse],
    ) -> None:
        try:
            response = self._transport.send(request, timeout)
            try:
                outcome.set_result(self._read(response, deadline, stop))
            finally:
                response.close()
        except Exception as error:  # noqa: BLE001 - handed to the waiting caller, which re-raises it
            outcome.set_exception(error)

    def _read(
        self, response: TransportResponse, deadline: Deadline, stop: threading.Event
    ) -> UpstreamResponse:
        declared = _header_number(response.header("Content-Length"))
        if declared is not None and declared > self._max_body_bytes:
            self._too_large()
        chunks: list[bytes] = []
        size = 0
        while chunk := response.read_chunk():
            if stop.is_set() or deadline.expired:
                raise UpstreamTimeoutError(self.service)
            size += len(chunk)
            if size > self._max_body_bytes:
                self._too_large()
            chunks.append(chunk)
        return UpstreamResponse(
            status=response.status,
            body=b"".join(chunks),
            retry_after=_header_number(response.header("Retry-After")),
        )

    def _too_large(self) -> NoReturn:
        logger.error(
            "event=upstream_body_too_large service=%s limit_bytes=%d",
            self.service,
            self._max_body_bytes,
        )
        raise UpstreamError(self.service)

    def _log(self, attempt: int, outcome: str, elapsed_ms: int) -> None:
        logger.info(
            "event=upstream_attempt service=%s attempt=%d %s elapsed_ms=%d",
            self.service,
            attempt,
            outcome if outcome.startswith("status=") else f"outcome={outcome}",
            elapsed_ms,
        )


def _header_number(value: str | None) -> int | None:
    """A whole non-negative number, or None. Retry-After may also be an HTTP date; the
    providers send seconds, so a date is ignored."""
    text = (value or "").strip()
    # isdigit() alone accepts characters such as "²" that int() rejects; longer values are
    # nonsense from a broken server, and very long ones make int() raise.
    if text.isascii() and text.isdigit() and len(text) <= _MAX_HEADER_DIGITS:
        return int(text)
    return None


def parse_json(service: str, body: bytes) -> object:
    """The decoded JSON body. NaN, infinite numbers and unparseable bodies are refused."""
    try:
        return json.loads(
            body, parse_constant=_refuse_constant, parse_int=_bounded_int, parse_float=_finite_float
        )
    except (ValueError, RecursionError) as error:
        raise malformed(service, "invalid JSON") from error


def malformed(service: str, reason: str) -> UpstreamError:
    """The error for a well-formed JSON body that does not have the expected shape."""
    logger.error("event=upstream_malformed_response service=%s reason=%r", service, reason)
    return UpstreamError(service)


def _bounded_int(text: str) -> int:
    # No provider sends integers this long; refusing them keeps parsing cheap and keeps a
    # 300-digit number from overflowing a float conversion later.
    if len(text) > _MAX_INT_DIGITS:
        raise ValueError(text[:20])
    return int(text)


def _finite_float(text: str) -> float:
    number = float(text)
    # 1e400 parses to infinity rather than failing.
    if not math.isfinite(number):
        raise ValueError(text[:20])
    return number


def _refuse_constant(name: str) -> NoReturn:
    raise ValueError(name)


def fail_for_status(service: str, request: UpstreamRequest, response: UpstreamResponse) -> NoReturn:
    """Raise the error for a response the adapter could not use."""
    if response.status in _REJECTED:
        logger.error(
            "event=upstream_rejected service=%s status=%d cause=key_rejected_or_quota_exhausted",
            service,
            response.status,
        )
        raise UpstreamUnavailableError(service)
    if response.status == _RATE_LIMITED:
        logger.warning("event=upstream_rate_limited service=%s", service)
        raise UpstreamUnavailableError(service, retry_after=response.retry_after)
    # Naming the host makes a moved or misconfigured base URL obvious in the logs.
    logger.error(
        "event=upstream_unexpected_status service=%s host=%s status=%d",
        service,
        urlsplit(request.url).hostname,
        response.status,
    )
    raise UpstreamError(service)


def is_success(response: UpstreamResponse) -> bool:
    return response.status in _HTTP_SUCCESS


class RequestsTransport:
    """The production transport over a shared requests.Session."""

    def __init__(self, session: requests.Session) -> None:
        self._session = session

    def send(self, request: UpstreamRequest, timeout: tuple[float, float]) -> TransportResponse:
        try:
            response = self._session.request(
                request.method,
                request.url,
                params=request.params,
                json=request.json,
                headers=dict(request.headers),
                timeout=timeout,
                stream=True,
                # A redirect would be a misconfigured base URL; never follow it with the key.
                allow_redirects=False,
            )
        except requests.ConnectTimeout as error:
            raise TransportError(str(error), timed_out=True, retryable=True) from error
        except requests.exceptions.InvalidHeader:
            # Its message repeats the header value, which may be the key.
            raise TransportError(_INVALID_HEADER, timed_out=False, retryable=False) from None
        except requests.Timeout as error:
            raise TransportError(str(error), timed_out=True, retryable=False) from error
        except requests.ConnectionError as error:
            raise TransportError(str(error), timed_out=False, retryable=True) from error
        except requests.RequestException as error:
            raise TransportError(str(error), timed_out=False, retryable=False) from error
        return _RequestsResponse(response)


class _RequestsResponse:
    def __init__(self, response: requests.Response) -> None:
        self._response = response
        self.status = response.status_code

    def header(self, name: str) -> str | None:
        return self._response.headers.get(name)

    def read_chunk(self) -> bytes:
        try:
            # read1 returns as soon as some data arrives, so the caller sees every piece.
            return self._response.raw.read1(_CHUNK_BYTES, decode_content=True)
        except urllib3.exceptions.ReadTimeoutError as error:
            raise TransportError(str(error), timed_out=True, retryable=False) from error
        except (urllib3.exceptions.HTTPError, OSError) as error:
            raise TransportError(str(error), timed_out=False, retryable=False) from error

    def close(self) -> None:
        self._response.close()
