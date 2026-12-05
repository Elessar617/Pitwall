"""The Jolpica answer stops at a byte limit and gives its own data error."""

import gzip
import json

import httpx
import httpx._client
import pytest
from conftest import wrap_transport

from pitwall.api import jolpica
from pitwall.api.jolpica import JolpicaClient
from pitwall.errors import DataParseError, JolpicaNetworkError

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
        return httpx.Response(200, content=EMPTY_RACES)

    async with JolpicaClient(transport=wrap_transport(handler)) as jolpica_client:
        await jolpica_client.get_races(2026)

    assert seen == ["gzip, deflate"]
