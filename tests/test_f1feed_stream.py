"""Frame event-stream bytes into records: any chunk split, many records for each line, a line cap."""

import pytest

from pitwall.f1feed import stream as stream_module
from pitwall.f1feed.errors import FeedProtocolError, FeedTooLargeError
from pitwall.f1feed.limits import MAX_LINE_BYTES
from pitwall.f1feed.stream import iter_records

RS = "\x1e"


async def feed(chunks):
    for chunk in chunks:
        yield chunk


async def collect(chunks):
    return [record async for record in iter_records(feed(chunks))]


def sized_line(size: int) -> bytes:
    """Return one data line of exactly `size` bytes without its line feed."""
    head, tail = b'data:{"a":"', b'"}'
    return head + b"x" * (size - len(head) - len(tail)) + tail


async def test_iter_records_gives_the_same_records_for_every_chunk_split():
    sample = (
        'data: {"n":"é€😀"}'
        + RS
        + '{"n":2}'
        + RS
        + "\n\n"
        + 'data:{"n":3}\r\n'
        + ": comment\n"
        + 'data:{"n":4}'
        + RS
        + "\n"
    ).encode()
    expected = [{"n": "é€😀"}, {"n": 2}, {"n": 3}, {"n": 4}]

    assert await collect([sample]) == expected
    for cut in range(len(sample) + 1):
        assert await collect([sample[:cut], sample[cut:]]) == expected, cut
    assert await collect([bytes([b]) for b in sample]) == expected


async def test_iter_records_reads_many_records_from_one_data_line():
    line = 'data:{"a":1}' + RS + '{"b":2}' + RS + '{"c":3}' + RS + "\n"

    assert await collect([line.encode()]) == [{"a": 1}, {"b": 2}, {"c": 3}]


async def test_iter_records_ignores_other_lines_and_strips_cr():
    stream = b'\n: ping\nevent: x\nid: 7\ndata:{"a":1}\r\n\r\nretry: 5\n'

    assert await collect([stream]) == [{"a": 1}]


async def test_iter_records_ignores_a_last_line_that_has_no_line_feed():
    assert await collect([b'data:{"a":1}\ndata:{"b":2}']) == [{"a": 1}]


async def test_iter_records_accepts_a_line_of_exactly_the_cap():
    line = sized_line(MAX_LINE_BYTES)

    assert len(line) == MAX_LINE_BYTES
    records = await collect([line + b"\n"])
    assert len(records) == 1
    assert len(records[0]["a"]) > MAX_LINE_BYTES - 20


async def test_iter_records_accepts_a_line_of_the_cap_that_ends_with_crlf():
    stream = sized_line(MAX_LINE_BYTES) + b"\r\n"

    # The cut points: no cut, before the CR, between the CR and the LF, and after the LF.
    for cut in (None, len(stream) - 2, len(stream) - 1):
        chunks = [stream] if cut is None else [stream[:cut], stream[cut:]]
        records = await collect(chunks)
        assert len(records) == 1, cut
        assert len(records[0]["a"]) > MAX_LINE_BYTES - 20, cut


@pytest.mark.parametrize("tail", [b"\r\n", b"\r\r\n", b"\n"])
async def test_iter_records_rejects_a_line_one_byte_over_the_cap_for_each_ending(tail):
    stream = sized_line(MAX_LINE_BYTES + 1) + tail

    for chunks in ([stream], [stream[:-1], stream[-1:]]):
        with pytest.raises(FeedTooLargeError):
            await collect(chunks)


async def test_iter_records_rejects_a_line_over_the_cap():
    with pytest.raises(FeedTooLargeError):
        await collect([sized_line(MAX_LINE_BYTES + 1) + b"\n"])


async def test_iter_records_rejects_a_line_over_the_cap_that_ends_in_a_later_chunk():
    line = sized_line(MAX_LINE_BYTES + 1) + b"\n"
    with pytest.raises(FeedTooLargeError):
        await collect([line[:500_000], line[500_000:]])


async def test_iter_records_stops_reading_after_cap_plus_one_chunk():
    chunk_size = 65_536
    taken = 0

    async def endless():
        nonlocal taken
        for _ in range(1_000):  # the test bound: 1000 chunks are far over the cap
            taken += chunk_size
            yield b"x" * chunk_size

    with pytest.raises(FeedTooLargeError):
        async for _ in iter_records(endless()):
            pass
    assert taken <= MAX_LINE_BYTES + chunk_size


async def test_iter_records_rejects_invalid_utf8():
    with pytest.raises(FeedProtocolError):
        await collect([b'data:{"a":"\xff\xfe"}\n'])


async def test_iter_records_passes_a_bad_record_as_a_protocol_error():
    with pytest.raises(FeedProtocolError):
        await collect([b"data:[1]\n"])


async def test_iter_records_keeps_the_records_before_a_bad_line():
    seen = []
    with pytest.raises(FeedProtocolError):
        async for record in iter_records(feed([b'data:{"ok":1}\ndata:oops\n'])):
            seen.append(record)
    assert seen == [{"ok": 1}]


async def collect_lines(chunks):
    return [texts async for texts in stream_module.iter_data_lines(feed(chunks))]


async def test_iter_data_lines_gives_the_records_of_each_line_as_a_list():
    sample = (
        'data: {"n":1}' + RS + '{"n":2}' + RS + "\n\n" + 'data:{"n":3}\r\n' + ": comment\n" + 'data:{"n":4}' + RS + "\n"
    ).encode()
    expected = [['{"n":1}', '{"n":2}'], ['{"n":3}'], ['{"n":4}']]

    assert await collect_lines([sample]) == expected
    for cut in range(len(sample) + 1):
        assert await collect_lines([sample[:cut], sample[cut:]]) == expected, cut
    assert await collect_lines([bytes([b]) for b in sample]) == expected


async def test_a_line_ends_at_a_line_feed_only():
    breaks = "".join(chr(code) for code in (0x0B, 0x0C, 0x1C, 0x1D, 0x85, 0x2028, 0x2029))
    first, second = f"first{breaks}end", f"second{breaks}end"
    stream = f"data:{first}{RS}{second}{RS}\n".encode()

    assert await collect_lines([stream]) == [[first, second]]
    for cut in range(len(stream) + 1):
        assert await collect_lines([stream[:cut], stream[cut:]]) == [[first, second]], cut


async def test_iter_records_parses_a_whole_line_before_it_yields_the_first_record():
    seen = []
    with pytest.raises(FeedProtocolError):
        async for record in iter_records(feed([b'data:{"ok":1}' + RS.encode() + b"oops\n"])):
            seen.append(record)

    assert seen == []
