"""Turn event-stream bytes into parsed feed records, with a cap on the size of one line."""

import contextlib
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any

from pitwall.f1feed.errors import BAD_UTF8, FeedProtocolError, FeedTooLargeError
from pitwall.f1feed.limits import MAX_LINE_BYTES
from pitwall.f1feed.records import parse_record

_DATA_PREFIX = b"data:"
_RECORD_SEPARATOR = "\x1e"


def _line_texts(line: bytes) -> list[str]:
    """Return the record texts of one line. A line without the data prefix holds none.

    The cap applies to the line without its trailing carriage return.
    Raise FeedTooLargeError for a line over the cap, and FeedProtocolError for bytes that are not UTF-8.
    """
    line = line.removesuffix(b"\r")
    if len(line) > MAX_LINE_BYTES:
        raise FeedTooLargeError
    if not line.startswith(_DATA_PREFIX):
        return []
    text: str | None
    try:
        text = line[len(_DATA_PREFIX) :].decode("utf-8")
    except UnicodeDecodeError:
        text = None
    # The raise is after the except block, so the error holds no context (the context would hold the bytes).
    if text is None:
        raise FeedProtocolError(BAD_UTF8)
    return [part for part in text.strip().split(_RECORD_SEPARATOR) if part.strip()]


def _is_over_cap(pending: bytearray) -> bool:
    """Return True when the unfinished line is over the cap. A last carriage return may belong to a CRLF ending."""
    carriage_return = 1 if pending.endswith(b"\r") else 0
    return len(pending) - carriage_return > MAX_LINE_BYTES


async def iter_data_lines(chunks: AsyncIterator[bytes]) -> AsyncGenerator[list[str]]:
    """Yield the record texts of each data line of the stream in order, for any split of the bytes into chunks.

    A line ends at a line feed only. A data line holds one or more records, which end at U+001E, so a line gives a
    list. The product and the recorder both read the stream through this function.

    Bound: the buffer holds one unfinished line. The function raises FeedTooLargeError as soon as that line
    passes MAX_LINE_BYTES (not counting a last carriage return), so the function holds at most the cap plus one
    carriage return plus one chunk of the source.
    The loop over the chunks ends with the source. Each inner pass moves past one line feed of a finite chunk.
    An unfinished last line is dropped when the stream ends: the client then reconnects with a new snapshot.
    """
    pending = bytearray()
    async for chunk in chunks:
        start = 0
        while (end := chunk.find(b"\n", start)) != -1:
            pending += chunk[start:end]
            line = bytes(pending)
            pending.clear()
            start = end + 1
            if texts := _line_texts(line):
                yield texts
        pending += chunk[start:]
        if _is_over_cap(pending):
            raise FeedTooLargeError


async def iter_records(chunks: AsyncIterator[bytes]) -> AsyncGenerator[dict[str, Any]]:
    """Yield each parsed record of the stream in order. A line is parsed whole before its first record is yielded."""
    async with contextlib.aclosing(iter_data_lines(chunks)) as lines:
        async for texts in lines:
            for record in [parse_record(text) for text in texts]:
                yield record
