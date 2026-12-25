"""The pings of the feed recorder: the log names each failed ping, and the reconnect rules do not change."""

import asyncio
from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import record_feed
from record_feed_fakes import END, END_TEXT, FakeClock, Server, Waits, data_line, record

PING = b'{"type": 6}\x1e'
PING_TYPE = "text/plain;charset=UTF-8"
TOKEN = "TOKEN-123"  # noqa: S105 - a made-up token of the fake feed
ADDRESS = f"https://feed.invalid/x?id={TOKEN}"
# A test that fails ends after this time. A test that passes waits for nothing.
GUARD_S = 5.0


class OpenStream(httpx.AsyncByteStream):
    """The body of a connection that gives one record and stays open until the server drops the client."""

    def __init__(self, dropped: asyncio.Event) -> None:
        self.dropped = dropped

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield data_line(record("A", 1))
        await self.dropped.wait()


@pytest.fixture(autouse=True)
def three_connections(monkeypatch: pytest.MonkeyPatch) -> None:
    """End each run after its third connection."""
    monkeypatch.setattr(record_feed, "MAX_CONNECTS", 3)


def ping_transport(server: Server, answers: Mapping[int, Sequence[int | Exception]]) -> httpx.MockTransport:
    """The transport of `server`, but ping k of connection n gets `answers[n][k]`: a status or an error.

    A connection of `answers` stays open until an error or until the ping after its answers, which gets no answer. Then
    the server drops it, as the real feed drops a client that is quiet for 30 s. Each other connection sends no ping,
    because its stream ends by itself. A ping with no connection id or with another type gets an AssertionError.
    """
    left = {n: list(pings) for n, pings in answers.items()}
    dropped = {n: asyncio.Event() for n in answers}

    async def handle(request: httpx.Request) -> httpx.Response:
        n = server.negotiates
        if request.method == "GET" and n in left:
            return httpx.Response(200, stream=OpenStream(dropped[n]))
        if request.content != PING:
            return server._handle(request)
        if (request.url.params.get("id"), request.headers.get("Content-Type")) != (TOKEN, PING_TYPE):
            left[n] = [AssertionError()]
        if not left[n]:
            dropped[n].set()
            await asyncio.Event().wait()
        answer = left[n].pop(0)
        if isinstance(answer, Exception):
            dropped[n].set()
            raise answer
        return httpx.Response(answer)

    return httpx.MockTransport(handle)


async def run_with_pings(
    out_dir: Path, answers: Mapping[int, Sequence[int | Exception]]
) -> tuple[list[str], list[float]]:
    """Record three connections. Return the texts of the log with no time, and each wait of the run."""
    clock = FakeClock(END - timedelta(seconds=1_000))
    waits = Waits(clock)
    server = Server((200, data_line(record("B", 2), record("C", 3)), False), connection_id=TOKEN)
    env = record_feed.Env(transport=ping_transport(server, answers), now=clock.now, sleep=waits)
    async with asyncio.timeout(GUARD_S):
        await record_feed.main(out_dir, END_TEXT, env)
        # The run cancels a ping task and does not wait for it, so that task can still write to the log here.
        await asyncio.gather(*asyncio.all_tasks() - {asyncio.current_task()}, return_exceptions=True)
    lines = (out_dir / "log.txt").read_text(encoding="utf-8").splitlines()
    return [line.split(" ", 1)[1] for line in lines], waits.seen


def log_with(*failed_pings: str) -> list[str]:
    """The complete log of the three connections, with one line for each failed ping of connection 2."""
    return [
        "connect 1 ok",
        "connect 1 ended, 2 records",
        "connect 2 ok",
        *(f"connect 2 ping failed: {text}" for text in failed_pings),
        "connect 2 ended, 1 records",
        "connect 3 ok",
        "connect 3 ended, 2 records",
        "done: 3 connects, 5 records",
    ]


def waits_with(pings: int) -> list[float]:
    """One wait before each ping of connection 2, and 5 s after each connection, because each one gave a record."""
    return [5, *[record_feed.PING_S] * pings, 5, 5]


PING_ERRORS = [
    httpx.ReadTimeout(ADDRESS),
    httpx.ConnectError(ADDRESS),
    httpx.InvalidURL(ADDRESS),
    UnicodeEncodeError("ascii", ADDRESS, 0, 1, TOKEN),
    RuntimeError(ADDRESS),
]


@pytest.mark.parametrize("error", PING_ERRORS, ids=lambda error: type(error).__name__)
async def test_an_error_of_a_ping_gives_one_log_line_with_its_type_and_ends_the_pings(tmp_path, error):
    log, waits = await run_with_pings(tmp_path, {2: [200, error]})

    assert log == log_with(type(error).__name__)
    assert waits == waits_with(pings=2)


async def test_the_ping_loop_hands_over_an_error_and_raises_nothing():
    lost = httpx.ReadError(ADDRESS)
    clock = FakeClock(END - timedelta(seconds=1_000))
    waits = Waits(clock)
    env = record_feed.Env(now=clock.now, sleep=waits)
    failures: list[Exception] = []
    # No negotiate comes before these pings, so the fake server counts them for connection 0.
    transport = ping_transport(Server((200, b"", False)), {0: [404, lost]})

    async with asyncio.timeout(GUARD_S), httpx.AsyncClient(transport=transport) as client:
        await record_feed.ping_loop(client, ADDRESS, {"Content-Type": PING_TYPE}, END, env, on_failure=failures.append)

    assert isinstance(failures[0], httpx.HTTPStatusError)
    assert failures[1:] == [lost]
    assert waits.seen == [record_feed.PING_S] * 2


async def test_a_ping_with_a_bad_status_gives_a_log_line_and_the_pings_go_on(tmp_path):
    log, waits = await run_with_pings(tmp_path, {2: [502, 200, 301, 404]})

    assert log == log_with("HTTPStatusError: 502", "HTTPStatusError: 301", "HTTPStatusError: 404")
    assert waits == waits_with(pings=5)


async def test_each_line_names_the_connection_of_its_ping(tmp_path):
    lost = httpx.ReadError(ADDRESS)

    log, waits = await run_with_pings(tmp_path, {1: [lost], 3: [404, lost]})

    assert log == [
        "connect 1 ok",
        "connect 1 ping failed: ReadError",
        "connect 1 ended, 1 records",
        "connect 2 ok",
        "connect 2 ended, 2 records",
        "connect 3 ok",
        "connect 3 ping failed: HTTPStatusError: 404",
        "connect 3 ping failed: ReadError",
        "connect 3 ended, 1 records",
        "done: 3 connects, 4 records",
    ]
    assert waits == [record_feed.PING_S, 5, 5, record_feed.PING_S, record_feed.PING_S, 5]


async def test_a_good_ping_and_a_ping_on_its_way_at_the_end_give_no_log_line(tmp_path):
    log, waits = await run_with_pings(tmp_path, {2: [200, 202]})

    assert log == log_with()
    assert waits == waits_with(pings=3)
