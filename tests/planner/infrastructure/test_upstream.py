import logging
import threading
import time
from itertools import repeat

import pytest

from planner.application.deadline import Deadline
from planner.application.errors import (
    UpstreamError,
    UpstreamTimeoutError,
    UpstreamUnavailableError,
)
from planner.infrastructure.upstream import (
    CONNECT_TIMEOUT_SECONDS,
    READ_TIMEOUT_SECONDS,
    TransportError,
    UpstreamClient,
    UpstreamRequest,
    UpstreamResponse,
    counting_attempts,
    fail_for_status,
    parse_json,
)
from tests.planner.infrastructure.fakes import FakeResponse, FakeTransport, hang, json_response

REQUEST = UpstreamRequest("GET", "https://upstream.test/route", headers={"Authorization": "k"})


class Sleeper:
    def __init__(self) -> None:
        self.pauses: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.pauses.append(seconds)


def client(
    transport: FakeTransport, sleeper: Sleeper | None = None, **kwargs: int
) -> UpstreamClient:
    return UpstreamClient(
        "test",
        transport,
        sleep=sleeper or Sleeper(),
        jitter=lambda low, high: (low + high) / 2,
        **kwargs,
    )


def test_returns_status_body_and_retry_hint() -> None:
    transport = FakeTransport(
        FakeResponse(status=200, chunks=(b'{"a":', b" 1}"), headers={"Retry-After": "7"})
    )
    response = client(transport).send(REQUEST, Deadline(5))
    assert response == UpstreamResponse(status=200, body=b'{"a": 1}', retry_after=7)
    assert transport.requests == [REQUEST]


def test_timeouts_are_capped_by_the_time_left() -> None:
    transport = FakeTransport(json_response("{}"), json_response("{}"))
    client(transport).send(REQUEST, Deadline(60))
    client(transport).send(REQUEST, Deadline(2))
    assert transport.timeouts[0] == (CONNECT_TIMEOUT_SECONDS, READ_TIMEOUT_SECONDS)
    connect, read = transport.timeouts[1]
    assert 1.9 < connect <= 2
    assert 1.9 < read <= 2


def test_an_expired_deadline_sends_nothing() -> None:
    deadline = Deadline(0.01)
    time.sleep(0.02)
    transport = FakeTransport()
    with pytest.raises(UpstreamTimeoutError):
        client(transport).send(REQUEST, deadline)
    assert transport.requests == []


def test_a_hang_before_the_response_ends_at_the_deadline() -> None:
    transport = FakeTransport(hang(2.0))
    started = time.monotonic()
    with pytest.raises(UpstreamTimeoutError):
        client(transport).send(REQUEST, Deadline(0.2))
    assert time.monotonic() - started < 0.6


def test_a_hang_after_the_headers_ends_at_the_deadline() -> None:
    response = FakeResponse(chunks=(b"{",), chunk_delay=2.0)
    started = time.monotonic()
    with pytest.raises(UpstreamTimeoutError):
        client(FakeTransport(response)).send(REQUEST, Deadline(0.2))
    assert time.monotonic() - started < 0.6


def test_a_slow_drip_ends_at_the_deadline_and_releases_the_connection() -> None:
    response = FakeResponse(chunks=repeat(b" "), chunk_delay=0.01)
    started = time.monotonic()
    with pytest.raises(UpstreamTimeoutError):
        client(FakeTransport(response)).send(REQUEST, Deadline(0.3))
    assert time.monotonic() - started < 0.7
    assert response.closed.wait(1.0)


def test_a_declared_oversized_body_is_refused_before_reading() -> None:
    response = FakeResponse(chunks=repeat(b"x"), headers={"Content-Length": "101"})
    with pytest.raises(UpstreamError):
        client(FakeTransport(response), max_body_bytes=100).send(REQUEST, Deadline(5))
    assert response.closed.is_set()


@pytest.mark.parametrize("length", ["\u00b9\u00b2", "9" * 5000])
def test_a_content_length_that_is_not_a_sane_number_is_ignored(length: str) -> None:
    response = FakeResponse(chunks=(b"{}",), headers={"Content-Length": length})
    assert client(FakeTransport(response)).send(REQUEST, Deadline(5)).body == b"{}"


def test_an_oversized_streamed_body_is_cut_off() -> None:
    response = FakeResponse(chunks=repeat(b"x" * 30))
    with pytest.raises(UpstreamError):
        client(FakeTransport(response), max_body_bytes=100).send(REQUEST, Deadline(5))
    assert response.closed.is_set()


def test_a_body_at_the_limit_is_accepted() -> None:
    transport = FakeTransport(FakeResponse(chunks=(b"x" * 60, b"x" * 40)))
    response = client(transport, max_body_bytes=100).send(REQUEST, Deadline(5))
    assert len(response.body) == 100


@pytest.mark.parametrize("status", [502, 503, 504])
def test_gateway_errors_are_retried_once_after_a_pause(status: int) -> None:
    sleeper = Sleeper()
    transport = FakeTransport(json_response("{}", status=status), json_response('{"ok": 1}'))
    response = client(transport, sleeper).send(REQUEST, Deadline(5))
    assert response.body == b'{"ok": 1}'
    assert len(transport.requests) == 2
    assert len(sleeper.pauses) == 1
    assert 0 < sleeper.pauses[0] < 1


def test_a_second_gateway_error_is_returned_to_the_caller() -> None:
    transport = FakeTransport(json_response("", status=503), json_response("", status=503))
    assert client(transport).send(REQUEST, Deadline(5)).status == 503
    assert len(transport.requests) == 2


@pytest.mark.parametrize("status", [400, 401, 403, 404, 429, 500])
def test_other_statuses_are_not_retried(status: int) -> None:
    transport = FakeTransport(json_response("{}", status=status))
    assert client(transport).send(REQUEST, Deadline(5)).status == status
    assert len(transport.requests) == 1


def test_no_retry_without_enough_time_left() -> None:
    transport = FakeTransport(json_response("", status=503), json_response("{}"))
    assert client(transport).send(REQUEST, Deadline(1.0)).status == 503
    assert len(transport.requests) == 1


def test_connection_failures_are_retried_then_reported_as_upstream_errors() -> None:
    refused = TransportError("refused", timed_out=False, retryable=True)
    transport = FakeTransport(refused, refused)
    with pytest.raises(UpstreamError):
        client(transport).send(REQUEST, Deadline(5))
    assert len(transport.requests) == 2


def test_a_connection_failure_then_success_returns_the_success() -> None:
    refused = TransportError("refused", timed_out=False, retryable=True)
    transport = FakeTransport(refused, json_response("{}"))
    assert client(transport).send(REQUEST, Deadline(5)).status == 200


def test_connect_timeouts_are_retried_then_reported_as_timeouts() -> None:
    slow = TransportError("connect timeout", timed_out=True, retryable=True)
    transport = FakeTransport(slow, slow)
    with pytest.raises(UpstreamTimeoutError):
        client(transport).send(REQUEST, Deadline(5))
    assert len(transport.requests) == 2


def test_read_timeouts_are_not_retried() -> None:
    transport = FakeTransport(TransportError("read timeout", timed_out=True, retryable=False))
    with pytest.raises(UpstreamTimeoutError):
        client(transport).send(REQUEST, Deadline(5))
    assert len(transport.requests) == 1


def test_a_failure_while_reading_the_body_is_an_upstream_error() -> None:
    class Broken(FakeResponse):
        def read_chunk(self) -> bytes:
            raise TransportError("reset", timed_out=False, retryable=False)

    with pytest.raises(UpstreamError):
        client(FakeTransport(Broken())).send(REQUEST, Deadline(5))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("30", 30),
        (" 5 ", 5),
        ("0", 0),
        ("-3", None),
        ("soon", None),
        ("Wed, 21 Oct", None),
        ("\u00b2", None),
        ("1" * 30, None),
        ("9" * 5000, None),
    ],
)
def test_retry_after_accepts_whole_seconds_only(value: str, expected: int | None) -> None:
    transport = FakeTransport(json_response("{}", status=429, **{"Retry-After": value}))
    assert client(transport).send(REQUEST, Deadline(5)).retry_after == expected


def test_attempts_are_logged_without_headers(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    transport = FakeTransport(json_response("", status=503), json_response("{}"))
    client(transport).send(REQUEST, Deadline(5))
    attempts = [
        r.getMessage() for r in caplog.records if "event=upstream_attempt" in r.getMessage()
    ]
    assert len(attempts) == 2
    assert "attempt=1" in attempts[0]
    assert "status=503" in attempts[0]
    assert "attempt=2" in attempts[1]
    assert "Authorization" not in caplog.text


def test_request_repr_hides_headers() -> None:
    assert "Authorization" not in repr(REQUEST)


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"not json",
        b"{",
        b'{"a": NaN}',
        b"\xff\xfe",
        b"[" * 100_000,
        b'{"a": ' + b"9" * 400 + b"}",
        b'{"a": 1e400}',
        b'{"a": -1e999}',
    ],
)
def test_malformed_json_is_an_upstream_error(body: bytes) -> None:
    with pytest.raises(UpstreamError):
        parse_json("test", body)


def test_json_is_parsed() -> None:
    assert parse_json("test", b'{"a": [1, 2.5]}') == {"a": [1, 2.5]}


@pytest.mark.parametrize("status", [401, 403])
def test_rejected_credentials_make_the_service_unavailable(
    status: int, caplog: pytest.LogCaptureFixture
) -> None:
    with pytest.raises(UpstreamUnavailableError) as raised:
        fail_for_status("test", REQUEST, UpstreamResponse(status, b"", None))
    assert raised.value.retry_after is None
    assert any(r.levelno == logging.ERROR for r in caplog.records)


def test_rate_limiting_makes_the_service_unavailable_with_the_hint() -> None:
    with pytest.raises(UpstreamUnavailableError) as raised:
        fail_for_status("test", REQUEST, UpstreamResponse(429, b"", 42))
    assert raised.value.retry_after == 42


@pytest.mark.parametrize("status", [200, 301, 400, 404, 410, 500, 502])
def test_any_other_status_is_an_upstream_error(status: int) -> None:
    with pytest.raises(UpstreamError):
        fail_for_status("test", REQUEST, UpstreamResponse(status, b"", None))


def test_attempts_are_counted_for_the_current_request() -> None:
    transport = FakeTransport(
        json_response("", status=503),
        json_response("{}"),
        TransportError("refused", timed_out=False, retryable=False),
    )
    with counting_attempts() as attempts:
        client(transport).send(REQUEST, Deadline(5))
        with pytest.raises(UpstreamError):
            client(transport).send(REQUEST, Deadline(5))
    assert attempts.count == 3


def test_attempts_outside_a_count_are_not_recorded() -> None:
    client(FakeTransport(json_response("{}"))).send(REQUEST, Deadline(5))
    with counting_attempts() as attempts:
        pass
    assert attempts.count == 0


def test_counts_do_not_leak_between_threads() -> None:
    def other_request() -> None:
        client(FakeTransport(json_response("{}"))).send(REQUEST, Deadline(5))

    with counting_attempts() as attempts:
        worker = threading.Thread(target=other_request)
        worker.start()
        worker.join()
    assert attempts.count == 0
