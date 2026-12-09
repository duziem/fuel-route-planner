import gzip
import json
from unittest import mock

import pytest
import requests
import responses
import urllib3.exceptions
from responses import matchers

from planner.application.deadline import Deadline
from planner.application.errors import UpstreamError
from planner.infrastructure.upstream import (
    RequestsTransport,
    TransportError,
    UpstreamClient,
    UpstreamRequest,
)

URL = "https://upstream.test/v1/route"


def send(request: UpstreamRequest) -> bytes:
    response = RequestsTransport(requests.Session()).send(request, (3.0, 8.0))
    chunks = []
    while chunk := response.read_chunk():
        chunks.append(chunk)
    response.close()
    return b"".join(chunks)


@responses.activate
def test_sends_params_json_and_headers_and_streams_the_body() -> None:
    responses.post(
        URL,
        body=b'{"ok": true}',
        match=[
            matchers.query_param_matcher({"a": "1"}),
            matchers.json_params_matcher({"x": [1, 2]}),
            matchers.header_matcher({"Authorization": "secret"}),
        ],
    )
    request = UpstreamRequest(
        "POST", URL, params={"a": "1"}, json={"x": [1, 2]}, headers={"Authorization": "secret"}
    )
    assert send(request) == b'{"ok": true}'


@responses.activate
def test_gzip_bodies_are_decoded() -> None:
    body = json.dumps({"points": list(range(5000))}).encode()
    responses.get(URL, body=gzip.compress(body), headers={"Content-Encoding": "gzip"})
    assert send(UpstreamRequest("GET", URL)) == body


@responses.activate
def test_a_compressed_body_is_capped_by_its_decoded_size() -> None:
    bomb = gzip.compress(b"\0" * 50_000_000)
    responses.get(URL, body=bomb, headers={"Content-Encoding": "gzip"})
    transport = RequestsTransport(requests.Session())
    client = UpstreamClient("test", transport, max_body_bytes=1_000_000)
    with pytest.raises(UpstreamError):
        client.send(UpstreamRequest("GET", URL), Deadline(5))


@responses.activate
def test_status_and_headers_are_exposed_and_redirects_not_followed() -> None:
    responses.get(
        URL, status=302, headers={"Location": "https://elsewhere.test/", "Retry-After": "3"}
    )
    response = RequestsTransport(requests.Session()).send(UpstreamRequest("GET", URL), (3.0, 8.0))
    assert response.status == 302
    assert response.header("retry-after") == "3"
    assert len(responses.calls) == 1


@pytest.mark.parametrize(
    ("error", "timed_out", "retryable"),
    [
        (requests.ConnectTimeout("connect"), True, True),
        (requests.ReadTimeout("read"), True, False),
        (requests.ConnectionError("refused"), False, True),
        (requests.TooManyRedirects("loop"), False, False),
    ],
)
@responses.activate
def test_send_failures_become_transport_errors(
    error: Exception, timed_out: bool, retryable: bool
) -> None:
    responses.get(URL, body=error)
    with pytest.raises(TransportError) as raised:
        RequestsTransport(requests.Session()).send(UpstreamRequest("GET", URL), (3.0, 8.0))
    assert (raised.value.timed_out, raised.value.retryable) == (timed_out, retryable)


@responses.activate
def test_an_invalid_header_never_repeats_its_value() -> None:
    request = UpstreamRequest("GET", URL, headers={"Authorization": "secret\nvalue"})
    with pytest.raises(TransportError) as raised:
        RequestsTransport(requests.Session()).send(request, (3.0, 8.0))
    assert "secret" not in str(raised.value)
    assert raised.value.__cause__ is None
    assert raised.value.__suppress_context__


@pytest.mark.parametrize(
    ("error", "timed_out"),
    [
        (urllib3.exceptions.ReadTimeoutError(None, URL, "read timed out"), True),  # type: ignore[arg-type]
        (urllib3.exceptions.ProtocolError("reset"), False),
        (ConnectionResetError("reset"), False),
    ],
)
@responses.activate
def test_body_read_failures_become_transport_errors(error: Exception, timed_out: bool) -> None:
    responses.get(URL, body=b"{}")
    response = RequestsTransport(requests.Session()).send(UpstreamRequest("GET", URL), (3.0, 8.0))
    with (
        mock.patch.object(urllib3.HTTPResponse, "read1", side_effect=error),
        pytest.raises(TransportError) as raised,
    ):
        response.read_chunk()
    assert raised.value.timed_out is timed_out
    assert raised.value.retryable is False
