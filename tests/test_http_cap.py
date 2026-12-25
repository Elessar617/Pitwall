"""read_capped reads a streamed answer up to a byte limit and says whether the answer passed it."""

import gzip
import zlib
from collections.abc import AsyncIterator

import httpx
import httpx._decoders
import pytest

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


async def test_read_capped_keeps_each_header_byte_for_byte():
    # httpx reads a header with a byte outside ASCII. It cannot write such a header again from text.
    sent = [(b"X-Note", b"caf\xe9"), (b"x-note", "café".encode()), (b"location", b"/caf\xe9")]
    response = httpx.Response(301, headers=sent, stream=CountingStream([b"[]"]))

    capped, _ = await read_capped(response, 100, REQUEST)

    assert capped.headers.raw == [*sent, (b"Content-Length", b"2")]


async def test_read_capped_removes_the_encoding_headers_in_each_spelling():
    # A server can send these names with capital letters, and the raw headers keep them.
    body = gzip.compress(b"[]")
    sent = [
        (b"Content-Encoding", b"gzip"),
        (b"CONTENT-LENGTH", str(len(body)).encode()),
        (b"Transfer-Encoding", b"chunked"),
    ]
    response = httpx.Response(200, headers=sent, stream=CountingStream([body]))

    capped, _ = await read_capped(response, 100, REQUEST)

    assert capped.content == b"[]"
    assert capped.headers.raw == [(b"Content-Length", b"2")]


async def test_read_capped_closes_the_stream_when_it_stops_early():
    response, stream = answer([b"x" * 10] * 100)

    await read_capped(response, 25, REQUEST)

    assert stream.closed >= 1


class FlaggedResponse(httpx.Response):
    """A response whose decoded stream is an async generator. The flag shows that the generator itself was closed."""

    decoded_stream_closed = False

    def aiter_bytes(self, chunk_size: int | None = None) -> AsyncIterator[bytes]:
        async def decoded() -> AsyncIterator[bytes]:
            try:
                for _ in range(100):
                    yield b"x" * 10
            finally:
                self.decoded_stream_closed = True

        return decoded()


async def test_an_early_stop_closes_the_decoded_stream():
    response = FlaggedResponse(200, stream=CountingStream([]))

    _, over = await read_capped(response, 25, REQUEST)

    # No garbage collection runs before this check, so only an explicit close can set the flag.
    assert over is True
    assert response.decoded_stream_closed is True


TWO_GZIP = gzip.compress(gzip.compress(b"[]"))
REFUSED_TEXT = "the answer has a content encoding that Pitwall does not read"
REFUSED = {
    "gzip_gzip": [("content-encoding", "gzip, gzip")],
    "gzip_deflate": [("content-encoding", "gzip, deflate")],
    "deflate_gzip": [("content-encoding", "deflate, gzip")],
    "two_header_lines": [("content-encoding", "gzip"), ("content-encoding", "gzip")],
    "upper_case": [("content-encoding", "GZIP, Gzip")],
    "br": [("content-encoding", "br")],
    "zstd": [("content-encoding", "zstd")],
    "three_layers": [("content-encoding", "gzip, gzip, gzip")],
}


@pytest.mark.parametrize("case", REFUSED)
async def test_a_content_encoding_without_a_growth_bound_is_refused_before_the_read(case):
    stream = CountingStream([TWO_GZIP])
    response = httpx.Response(200, headers=REFUSED[case], stream=stream)

    with pytest.raises(httpx.DecodingError) as raised:
        await read_capped(response, 1000, REQUEST)

    assert str(raised.value) == REFUSED_TEXT
    assert stream.pulled == 0
    assert stream.closed >= 1


BOUNDED = {
    "none": ([], b"[]"),
    "identity": ([("content-encoding", "identity")], b"[]"),
    "gzip": ([("content-encoding", "gzip")], gzip.compress(b"[]")),
    "deflate": ([("content-encoding", "deflate")], zlib.compress(b"[]")),
    "gzip_identity": ([("content-encoding", "gzip, identity")], gzip.compress(b"[]")),
    "unknown_value": ([("content-encoding", "x-unknown")], b"[]"),
}


@pytest.mark.parametrize("case", BOUNDED)
async def test_a_bounded_content_encoding_is_read(case):
    headers, body = BOUNDED[case]
    response = httpx.Response(200, headers=headers, stream=CountingStream([body]))

    capped, over = await read_capped(response, 1000, REQUEST)

    assert (capped.content, over) == (b"[]", False)


async def test_a_decode_error_in_the_body_closes_the_response():
    stream = CountingStream([b"[]"])
    response = httpx.Response(200, headers={"content-encoding": "gzip"}, stream=stream)

    with pytest.raises(httpx.DecodingError):
        await read_capped(response, 1000, REQUEST)

    assert stream.closed >= 1


def test_httpx_decodes_no_coding_that_the_rule_does_not_name():
    named = {"gzip", "deflate", "br", "zstd", "identity"}

    assert set(httpx._decoders.SUPPORTED_DECODERS) <= named
