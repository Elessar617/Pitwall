"""The recording transport of the live probe stops at the byte limit of the client and says so in the ledger."""

import gzip
import json
from pathlib import Path

import httpx
import live_probe_ledger
import pytest
from conftest import wrap_transport
from live_probe import Ledger, RecordingTransport, read_ledger
from pacing_fakes import FakeClock, token_answer

from pitwall.openf1 import client as client_module
from pitwall.openf1.auth import OpenF1Credentials
from pitwall.openf1.client import OpenF1Client
from pitwall.openf1.errors import OpenF1DataError
from pitwall.openf1.pacer import RequestPacer

LIMIT = 16_000_000
NOW = live_probe_ledger.datetime(2026, 5, 24, 20, 32, 35, tzinfo=live_probe_ledger.UTC)
CHUNK = 1_000_000
CREDS = OpenF1Credentials(username="me", password="pw-SECRET-1")  # noqa: S106 - made-up test value
DETAIL = "the response body is over 16000000 bytes"


class CountingStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks
        self.pulled = 0

    async def __aiter__(self):
        for chunk in self.chunks:
            self.pulled += 1
            yield chunk

    async def aclose(self) -> None:
        return None


def padded_list(size: int) -> bytes:
    return b"[" + b" " * (size - 2) + b"]"


def recorder(handler, tmp_path: Path) -> tuple[RecordingTransport, Ledger]:
    ledger = Ledger(tmp_path / "ledger.jsonl")
    return RecordingTransport(wrap_transport(handler), ledger, lambda: NOW), ledger


async def get(transport: RecordingTransport, path: str = "/v1/sessions") -> httpx.Response:
    async with httpx.AsyncClient(transport=transport) as client:
        return await client.get(f"https://api.openf1.org{path}")


def test_the_probe_limit_is_the_client_limit():
    assert live_probe_ledger.MAX_BODY_BYTES == client_module.MAX_BODY_BYTES == LIMIT


async def test_the_recording_transport_passes_an_answer_of_exactly_the_limit(tmp_path):
    transport, ledger = recorder(lambda request: httpx.Response(200, content=padded_list(LIMIT)), tmp_path)

    response = await get(transport)

    assert len(response.content) == LIMIT
    assert ledger.records[0]["bytes"] == LIMIT
    assert ledger.records[0]["detail"] is None


async def test_the_recording_transport_stops_at_the_first_chunk_over_the_limit(tmp_path):
    stream = CountingStream([b"x" * CHUNK] * 100)
    transport, ledger = recorder(lambda request: httpx.Response(200, stream=stream), tmp_path)

    response = await get(transport)

    assert stream.pulled == 17
    assert len(response.content) == 17 * CHUNK
    record = read_ledger(ledger.path)[0]
    assert (record["status"], record["error"], record["detail"]) == (200, None, DETAIL)
    assert record["bytes"] == 17 * CHUNK


def over_the_limit_client(body: bytes, tmp_path: Path) -> tuple[OpenF1Client, Ledger]:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return token_answer()
        return httpx.Response(200, content=body)

    transport, ledger = recorder(handler, tmp_path)
    clock = FakeClock()
    client = OpenF1Client(transport=transport, sleep=clock.sleep, credentials=CREDS, pacer=RequestPacer(clock=clock))
    return client, ledger


async def test_the_client_gets_the_data_error_through_the_recording_transport(tmp_path):
    client, ledger = over_the_limit_client(padded_list(LIMIT), tmp_path)
    async with client:
        assert await client.get_sessions("latest") == []
    assert [r["path"] for r in ledger.records] == ["/token", "/v1/sessions"]

    client, over_ledger = over_the_limit_client(padded_list(LIMIT + 1), tmp_path / "over")
    over_ledger.path.parent.mkdir()
    async with client:
        with pytest.raises(OpenF1DataError) as info:
            await client.get_sessions("latest")

    assert str(info.value) == "OpenF1 response body is over 16000000 bytes"
    assert (info.value.__cause__, info.value.__context__) == (None, None)
    assert [r["path"] for r in over_ledger.records] == ["/token", "/v1/sessions"]


class RawChunks(httpx.AsyncByteStream):
    def __init__(self, raw: bytes) -> None:
        self.raw = raw

    async def __aiter__(self):
        for start in range(0, len(self.raw), 4096):
            yield self.raw[start : start + 4096]


async def test_the_recording_transport_counts_decoded_bytes(tmp_path, monkeypatch):
    monkeypatch.setattr(live_probe_ledger, "MAX_BODY_BYTES", 1000)
    raw = gzip.compress(padded_list(5000))
    transport, ledger = recorder(
        lambda request: httpx.Response(200, headers={"content-encoding": "gzip"}, stream=RawChunks(raw)), tmp_path
    )

    await get(transport)

    assert len(raw) < 1000
    assert json.loads(json.dumps(ledger.records[0]["detail"])) == "the response body is over 1000 bytes"


class ClosingStream(httpx.AsyncByteStream):
    def __init__(self) -> None:
        self.closed = 0

    async def __aiter__(self):
        yield gzip.compress(gzip.compress(b"[]"))

    async def aclose(self) -> None:
        self.closed += 1


async def test_the_recording_transport_records_a_stacked_content_encoding_and_closes_the_answer(tmp_path):
    stream = ClosingStream()
    transport, ledger = recorder(
        lambda request: httpx.Response(200, headers={"content-encoding": "gzip, gzip"}, stream=stream), tmp_path
    )

    with pytest.raises(httpx.DecodingError):
        await get(transport)

    assert ledger.records[0]["error"] == "DecodingError"
    assert stream.closed >= 1
