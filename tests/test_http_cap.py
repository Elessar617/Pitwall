"""read_capped reads a streamed answer up to a byte limit and says whether the answer passed it."""

import gzip

import httpx
from pitwall.http_cap import read_capped

REQUEST = httpx.Request("GET", "https://example.test/answer")


class CountingStream(httpx.AsyncByteStream):
    """A stream of fixed chunks. It counts the chunks that a reader pulls and the closes."""

    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks
        self.pulled = 0
        self.closed = 0

    async def __aiter__(self):
        for chunk in self.chunks:
            self.pulled += 1
            yield chunk

    async def aclose(self) -> None:
        self.closed += 1


def answer(chunks: list[bytes], **headers: str) -> tuple[httpx.Response, CountingStream]:
    stream = CountingStream(chunks)
    return httpx.Response(200, headers=headers, stream=stream), stream


async def test_read_capped_returns_the_flag_false_at_exactly_the_limit():
    response, _ = answer([b"a" * 10, b"b" * 10])

    capped, over = await read_capped(response, 20, REQUEST)

    assert over is False
    assert capped.content == b"a" * 10 + b"b" * 10


async def test_read_capped_returns_the_flag_true_one_byte_over():
    response, _ = answer([b"a" * 10, b"b" * 11])

    _, over = await read_capped(response, 20, REQUEST)

    assert over is True


async def test_read_capped_stops_pulling_chunks_after_the_limit():
    response, stream = answer([b"x" * 10] * 100)

    capped, over = await read_capped(response, 25, REQUEST)

    assert over is True
    assert stream.pulled == 3
    assert len(capped.content) == 30


async def test_read_capped_counts_the_decoded_bytes_of_a_gzip_stream():
    decoded = b"[" + b" " * 4998 + b"]"
    raw = gzip.compress(decoded)
    chunks = [raw[i : i + 4096] for i in range(0, len(raw), 4096)]
    response, _ = answer(chunks, **{"content-encoding": "gzip"})

    capped, over = await read_capped(response, 1000, REQUEST)

    assert len(raw) < 1000
    assert over is True
    assert len(capped.content) >= 1000


async def test_read_capped_keeps_the_status_and_headers_but_not_the_encoding_headers():
    response, _ = answer(
        [b"[]"],
        **{
            "x-test": "kept",
            "retry-after": "3",
            "content-length": "999",
            "transfer-encoding": "chunked",
            "content-encoding": "identity",
        },
    )

    capped, _ = await read_capped(response, 100, REQUEST)

    assert capped.status_code == 200
    assert capped.headers["x-test"] == "kept"
    assert capped.headers["retry-after"] == "3"
    assert "content-encoding" not in capped.headers
    assert "transfer-encoding" not in capped.headers
    assert capped.headers["content-length"] == "2"
    assert capped.request is REQUEST
    assert capped.json() == []


async def test_read_capped_closes_the_stream_when_it_stops_early():
    response, stream = answer([b"x" * 10] * 100)

    await read_capped(response, 25, REQUEST)

    assert stream.closed >= 1
