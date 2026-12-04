import contextlib
from collections.abc import AsyncGenerator
from typing import cast

import httpx

# These headers describe the wire form of the body. The rebuilt response holds the decoded body, so they would lie.
_WIRE_HEADERS = frozenset({"content-encoding", "content-length", "transfer-encoding"})
# The values that httpx can decode. A value outside this set is ignored by httpx, and the body stays as it is.
_DECODABLE = frozenset({"gzip", "deflate", "br", "zstd"})
# One zlib layer grows a raw chunk of 65536 bytes by about 1032 times at most. A second layer multiplies that figure.
_BOUNDED_LAYERS = frozenset({"gzip", "deflate"})


def require_bounded_coding(response: httpx.Response, request: httpx.Request) -> None:
    """Raise httpx.DecodingError when the content encoding has no growth bound that Pitwall accepts.

    It accepts no layer, or exactly one gzip or deflate layer. A stacked encoding, br and zstd are refused.
    """
    values = [
        value.strip().lower() for line in response.headers.get_list("content-encoding") for value in line.split(",")
    ]
    layers = [value for value in values if value in _DECODABLE]
    if not layers or (len(layers) == 1 and layers[0] in _BOUNDED_LAYERS):
        return
    raise httpx.DecodingError("the answer has a content encoding that Pitwall does not read", request=request)  # noqa: TRY003 - the message names the refused content encoding


async def read_capped(response: httpx.Response, limit: int, request: httpx.Request) -> tuple[httpx.Response, bool]:
    """Read the decoded body of a streamed response, and stop at the first chunk that passes `limit`.

    Bound: the content encoding is checked before the first read (one zlib layer at most), so one raw chunk of
    65536 bytes decodes to about 67.6 MB at most. The loop ends at the end of the stream or at the first chunk
    that takes the total past `limit`. So the content holds at most `limit` bytes plus one decoded chunk.
    zlib grows its output buffer by doubling, so the decode of that one chunk takes about 150 MB at its peak
    (measured 148.6 MB).
    The function raises nothing for a size. A caller that sees the flag must not copy the content into an error.
    Ownership: the function closes the response on each exit, also when the encoding is refused or the decode fails.
    """
    chunks: list[bytes] = []
    total = 0
    over = False
    try:
        require_bounded_coding(response, request)
        # httpx declares an AsyncIterator, and the object is an async generator that has aclose().
        decoded = cast(AsyncGenerator[bytes], response.aiter_bytes())
        async with contextlib.aclosing(decoded) as stream:
            async for chunk in stream:
                chunks.append(chunk)
                total += len(chunk)
                if total > limit:
                    over = True
                    break
    finally:
        await response.aclose()
    headers = [(name, value) for name, value in response.headers.multi_items() if name.lower() not in _WIRE_HEADERS]
    return httpx.Response(response.status_code, headers=headers, content=b"".join(chunks), request=request), over
