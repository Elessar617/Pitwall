"""Each OpenF1 answer stops at a byte limit and gives its own data error."""

import gzip
import json

import httpx
import httpx._client
import pytest
from conftest import wrap_transport
from pacing_fakes import SECRET_PASSWORD, FakeClock, Recorder, token_answer

from pitwall.api import jolpica
from pitwall.api.jolpica import JolpicaClient
from pitwall.errors import DataParseError, JolpicaNetworkError
from pitwall.openf1 import client as client_module
from pitwall.openf1.auth import OpenF1Credentials
from pitwall.openf1.client import OpenF1Client
from pitwall.openf1.errors import OpenF1DataError, OpenF1Error, OpenF1NetworkError
from pitwall.openf1.pacer import RequestPacer

# Measured on the local capture: the whole-session intervals answer has 3216688 bytes, the largest one.
LARGEST_REAL_OPENF1_ANSWER = 3_216_688
# The pinned limit as a literal: the test fails when the limit moves.
LIMIT = 16_000_000
CREDS = OpenF1Credentials(username="me", password=SECRET_PASSWORD)
SMALL_LIMIT = 2000


def padded_list(size: int) -> bytes:
    """An empty JSON list padded with spaces to exactly `size` bytes."""
    return b"[" + b" " * (size - 2) + b"]"


def make_client(rec: Recorder, clock: FakeClock, creds: OpenF1Credentials | None) -> OpenF1Client:
    return OpenF1Client(transport=rec.transport, sleep=clock.sleep, credentials=creds, pacer=RequestPacer(clock=clock))


def serving(body: bytes, status: int = 200, **headers: str):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return token_answer()
        return httpx.Response(status, content=body, headers=headers)

    return handler


def test_the_openf1_limit_is_at_least_four_times_the_largest_real_answer():
    assert client_module.MAX_BODY_BYTES == 16_000_000
    assert client_module.MAX_BODY_BYTES >= 4 * LARGEST_REAL_OPENF1_ANSWER


@pytest.mark.parametrize("creds", [CREDS, None], ids=["with_credentials", "without_credentials"])
async def test_an_openf1_answer_of_exactly_the_limit_is_read(creds):
    clock = FakeClock()
    rec = Recorder(serving(padded_list(LIMIT)), clock)

    async with make_client(rec, clock, creds) as client:
        sessions = await client.get_sessions("latest")

    assert sessions == []


@pytest.mark.parametrize(("creds", "methods"), [(CREDS, ["POST", "GET"]), (None, ["GET"])], ids=["with", "without"])
async def test_an_openf1_answer_one_byte_over_the_limit_is_an_openf1_data_error(creds, methods):
    clock = FakeClock()
    rec = Recorder(serving(padded_list(LIMIT + 1)), clock)

    async with make_client(rec, clock, creds) as client:
        with pytest.raises(OpenF1DataError) as info:
            await client.get_sessions("latest")

    assert str(info.value) == "OpenF1 response body is over 16000000 bytes"
    assert isinstance(info.value, OpenF1Error)
    assert isinstance(info.value, DataParseError)
    assert (info.value.__cause__, info.value.__context__) == (None, None)
    assert [r.method for r in rec.requests] == methods
    assert clock.waits == []


@pytest.mark.parametrize("status", [404, 429, 500])
async def test_an_answer_over_the_limit_wins_over_its_status(status):
    clock = FakeClock()
    rec = Recorder(serving(padded_list(LIMIT + 1), status=status), clock)

    async with make_client(rec, clock, None) as client:
        with pytest.raises(OpenF1DataError, match="over 16000000 bytes"):
            await client.get_sessions("latest")

    assert len(rec.gets) == 1
    assert clock.waits == []


class RawChunks(httpx.AsyncByteStream):
    def __init__(self, raw: bytes) -> None:
        self.raw = raw

    async def __aiter__(self):
        for start in range(0, len(self.raw), 4096):
            yield self.raw[start : start + 4096]


def gzip_answer(size: int):
    raw = gzip.compress(padded_list(size))
    assert len(raw) < 1000

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-encoding": "gzip"}, stream=RawChunks(raw))

    return handler


async def test_the_limit_counts_decoded_bytes(monkeypatch):
    monkeypatch.setattr(client_module, "MAX_BODY_BYTES", 1000)
    clock = FakeClock()

    async with make_client(Recorder(gzip_answer(5000), clock), clock, None) as client:
        with pytest.raises(OpenF1DataError, match="over 1000 bytes"):
            await client.get_sessions("latest")
    async with make_client(Recorder(gzip_answer(900), clock), clock, None) as client:
        assert await client.get_sessions("latest") == []


def token_body(size: int) -> bytes:
    """A usable token answer of exactly `size` bytes."""
    head = b'{"access_token": "tok-first", "expires_in": 3600, "pad": "'
    return head + b"x" * (size - len(head) - 2) + b'"}'


def token_then_empty(token: bytes):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, content=token)
        return httpx.Response(200, content=b"[]")

    return handler


async def test_a_token_answer_of_exactly_the_limit_is_read(monkeypatch):
    monkeypatch.setattr(client_module, "MAX_BODY_BYTES", SMALL_LIMIT)
    clock = FakeClock()
    rec = Recorder(token_then_empty(token_body(SMALL_LIMIT)), clock)

    async with make_client(rec, clock, CREDS) as client:
        assert await client.get_sessions("latest") == []

    assert [r.method for r in rec.requests] == ["POST", "GET"]


async def test_a_token_answer_one_byte_over_the_limit_is_an_openf1_data_error(monkeypatch):
    monkeypatch.setattr(client_module, "MAX_BODY_BYTES", SMALL_LIMIT)
    clock = FakeClock()
    rec = Recorder(token_then_empty(token_body(SMALL_LIMIT + 1)), clock)

    async with make_client(rec, clock, CREDS) as client:
        with pytest.raises(OpenF1DataError) as info:
            await client.get_sessions("latest")

    assert str(info.value) == "OpenF1 response body is over 2000 bytes"
    assert (info.value.__cause__, info.value.__context__) == (None, None)
    assert SECRET_PASSWORD not in str(info.value)
    assert "tok-first" not in str(info.value)
    assert [r.method for r in rec.requests] == ["POST"]


# Measured on the tracked recording: the largest Jolpica file has 20187 bytes for 22 records.
LARGEST_REAL_JOLPICA_ANSWER = 20_187
JOLPICA_LIMIT = 1_000_000
EMPTY_RACES = json.dumps({"MRData": {"total": "0", "RaceTable": {"Races": []}}}).encode()


def test_the_jolpica_limit_is_at_least_four_times_the_largest_real_answer():
    assert jolpica.MAX_BODY_BYTES == JOLPICA_LIMIT
    assert jolpica.MAX_BODY_BYTES >= 4 * LARGEST_REAL_JOLPICA_ANSWER


def jolpica_serving(size: int, requests: list[httpx.Request]):
    body = EMPTY_RACES + b" " * (size - len(EMPTY_RACES))

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, content=body)

    return wrap_transport(handler)


async def test_a_jolpica_answer_of_exactly_the_limit_is_read():
    async with JolpicaClient(transport=jolpica_serving(JOLPICA_LIMIT, [])) as client:
        assert await client.get_races(2026) == []


async def test_a_jolpica_answer_one_byte_over_the_limit_is_a_data_parse_error():
    requests: list[httpx.Request] = []
    async with JolpicaClient(transport=jolpica_serving(JOLPICA_LIMIT + 1, requests)) as client:
        with pytest.raises(DataParseError) as info:
            await client.get_races(2026)

    assert str(info.value) == "Response body is over 1000000 bytes"
    assert len(requests) == 1


TWO_GZIP = gzip.compress(gzip.compress(b"[]"))


class CountingStream(httpx.AsyncByteStream):
    def __init__(self) -> None:
        self.pulled = 0

    async def __aiter__(self):
        self.pulled += 1
        yield TWO_GZIP

    async def aclose(self) -> None:
        return None


def stacked_handler(stream: CountingStream):
    return lambda request: httpx.Response(200, headers={"content-encoding": "gzip, gzip"}, stream=stream)


async def test_a_data_answer_with_two_gzip_layers_is_a_network_error():
    stream, clock = CountingStream(), FakeClock()

    async with make_client(Recorder(stacked_handler(stream), clock), clock, None) as client:
        with pytest.raises(OpenF1NetworkError, match="does not read"):
            await client.get_sessions("latest")

    assert stream.pulled == 0


async def test_a_token_answer_with_two_gzip_layers_is_a_network_error():
    stream, clock = CountingStream(), FakeClock()
    rec = Recorder(stacked_handler(stream), clock)

    async with make_client(rec, clock, CREDS) as client:
        with pytest.raises(OpenF1NetworkError, match="does not read"):
            await client.get_sessions("latest")

    assert stream.pulled == 0
    assert [r.method for r in rec.requests] == ["POST"]


async def test_a_jolpica_answer_with_two_gzip_layers_is_a_network_error():
    stream = CountingStream()

    async with JolpicaClient(transport=wrap_transport(stacked_handler(stream))) as client:
        with pytest.raises(JolpicaNetworkError, match="does not read"):
            await client.get_races(2026)

    assert stream.pulled == 0


async def test_each_client_asks_for_gzip_and_deflate_only(monkeypatch):
    monkeypatch.setattr(httpx._client, "ACCEPT_ENCODING", "gzip, deflate, br, zstd")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["accept-encoding"])
        return httpx.Response(200, content=EMPTY_RACES if "races" in request.url.path else b"[]")

    async with OpenF1Client(transport=wrap_transport(handler)) as openf1:
        await openf1.get_sessions("latest")
    async with JolpicaClient(transport=wrap_transport(handler)) as jolpica_client:
        await jolpica_client.get_races(2026)

    assert seen == ["gzip, deflate", "gzip, deflate"]
