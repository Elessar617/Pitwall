"""Turn event-stream bytes into parsed feed records, with a cap on the size of one line."""

from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any

from pitwall.f1feed.errors import BAD_UTF8, FeedProtocolError, FeedTooLargeError
from pitwall.f1feed.limits import MAX_LINE_BYTES
from pitwall.f1feed.records import parse_record

_DATA_PREFIX = b"data:"
_RECORD_SEPARATOR = "\x1e"


def _line_records(line: bytes) -> list[dict[str, Any]]:
    """Return the records of one line. A line without the data prefix holds none.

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
    return [parse_record(part) for part in text.strip().split(_RECORD_SEPARATOR) if part.strip()]


def _is_over_cap(pending: bytearray) -> bool:
    """Return True when the unfinished line is over the cap. A last carriage return may belong to a CRLF ending."""
    carriage_return = 1 if pending.endswith(b"\r") else 0
    return len(pending) - carriage_return > MAX_LINE_BYTES


async def iter_records(chunks: AsyncIterator[bytes]) -> AsyncGenerator[dict[str, Any]]:
    """Yield each record of the stream in order, for any split of the bytes into chunks.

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
            for record in _line_records(line):
                yield record
        pending += chunk[start:]
        if _is_over_cap(pending):
            raise FeedTooLargeError
