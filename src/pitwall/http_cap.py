import contextlib
from collections.abc import AsyncGenerator
from typing import cast

import httpx

# These headers describe the wire form of the body. The rebuilt response holds the decoded body, so they would lie.
_WIRE_HEADERS = frozenset({"content-encoding", "content-length", "transfer-encoding"})


async def read_capped(response: httpx.Response, limit: int, request: httpx.Request) -> tuple[httpx.Response, bool]:
    """Read the decoded body of a streamed response, and stop at the first chunk that passes `limit`.

    Bound: the loop ends at the end of the stream or at the first chunk that takes the total past `limit`.
    So the content holds at most `limit` bytes plus one decoded chunk. The function raises nothing for a size.
    A caller that sees the flag must not copy the content into an error, because the content is large.
    Ownership: an early stop closes the response. The caller still closes a response that it opened.
    """
    chunks: list[bytes] = []
    total = 0
    over = False
    # httpx declares an AsyncIterator, and the object is an async generator that has aclose().
    decoded = cast(AsyncGenerator[bytes], response.aiter_bytes())
    async with contextlib.aclosing(decoded) as stream:
        async for chunk in stream:
            chunks.append(chunk)
            total += len(chunk)
            if total > limit:
                over = True
                break
    if over:
        await response.aclose()
    headers = [(name, value) for name, value in response.headers.multi_items() if name.lower() not in _WIRE_HEADERS]
    return httpx.Response(response.status_code, headers=headers, content=b"".join(chunks), request=request), over
