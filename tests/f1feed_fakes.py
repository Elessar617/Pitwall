"""A fake feed server for the f1feed client tests. It runs on httpx.MockTransport and opens no socket."""

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx

from pitwall.f1feed.client import FeedClient, FeedPolicy
from pitwall.f1feed.errors import FeedError

RS = "\x1e"
# A guard against a hung test. A passing test never waits for it. On a busy computer, a test that reads a complete
# fixture can need more than 5 seconds, so a limit of 5 seconds is too low.
GUARD_S = 30.0
NO_SLEEP = "no sleep call with the delay arrived"
ENDED = "the iterator ended"


class Drop:
    """A script item: the stream ends here."""


@dataclass
class Raise:
    """A script item: the stream raises this exception here."""

    exc: BaseException


@dataclass
class WaitFor:
    """A script item: the stream waits here until the event is set."""

    event: asyncio.Event


def sse(*records: Any) -> bytes:
    """Return one event-stream data line that holds the records, each ended by the record separator."""
    return ("data: " + "".join(json.dumps(record, separators=(",", ":")) + RS for record in records) + "\n").encode()


def snapshot_record(result: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "type": 3,
        "invocationId": "0",
        "result": {"Heartbeat": {"Utc": "x"}, "TimingData": {"Lines": {}}} if result is None else result,
    }


def change_record(topic: str, change: Any, stamp: Any = "2026-12-04T13:45:05.11Z") -> dict[str, Any]:
    return {"type": 1, "target": "feed", "arguments": [topic, change, stamp]}


def good_script(*extra: Any) -> list[Any]:
    """Return a script with the handshake answer and the snapshot, then the extra items."""
    return [sse({}), sse(snapshot_record()), *extra]


# Only the list of bytes can hold a header outside ASCII.
Headers = dict[str, str] | list[tuple[str, str]] | list[tuple[bytes, bytes]]


def _answer(status: int, body: bytes, headers: Headers | None = None) -> httpx.Response:
    """Build a response from a stream, so that httpx does not decode the body before the client reads it."""
    return httpx.Response(status, headers=headers, stream=httpx.ByteStream(body))


class FakeStream(httpx.AsyncByteStream):
    """The body of the stream response. It follows a script, and it records its own close."""

    def __init__(self, script: list[Any]) -> None:
        self.script = script
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for item in self.script:
            if isinstance(item, bytes):
                yield item
            elif isinstance(item, Drop):
                return
            elif isinstance(item, Raise):
                raise item.exc
            else:
                await item.event.wait()

    async def aclose(self) -> None:
        self.closed = True


@dataclass
class Conn:
    """One connection of the fake: how it answers negotiate, the stream open and each POST."""

    negotiate_status: int = 200
    conn_id: str = "id-1"
    negotiate_body: bytes | None = None
    # A header list (not a dict) can hold the same name twice, such as two Set-Cookie headers.
    negotiate_headers: Headers = field(default_factory=dict)
    stream_status: int = 200
    stream_headers: Headers = field(default_factory=dict)
    script: list[Any] = field(default_factory=lambda: good_script(WaitFor(asyncio.Event())))
    post_statuses: list[int] = field(default_factory=list)
    post_body: bytes = b""
    post_headers: Headers = field(default_factory=dict)
    # The index of a POST maps to an exception that the fake raises instead of an answer.
    post_errors: dict[int, Exception] = field(default_factory=dict)
    # A name of a checkpoint (negotiate, stream, post0, post1, ...) maps to an event that never opens.
    holds: set[str] = field(default_factory=set)
    on_negotiate: Any = None


class FakeFeed:
    """The fake server. It answers by the list of connections, and it records each request."""

    def __init__(self, *connections: Conn) -> None:
        self.connections = list(connections)
        self.requests: list[httpx.Request] = []
        self.posted: list[bytes] = []
        self.streams: list[FakeStream] = []
        self.negotiates = 0
        self._post_counts: dict[int, int] = {}
        self.stream_opens = 0
        self._reached: dict[str, asyncio.Event] = {}
        self._never = asyncio.Event()

    def reached(self, name: str) -> asyncio.Event:
        return self._reached.setdefault(name, asyncio.Event())

    async def wait_reached(self, name: str) -> None:
        """Wait until a request reaches the checkpoint. The guard fails the test and never decides its result."""
        async with asyncio.timeout(GUARD_S):
            await self.reached(name).wait()

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    async def _checkpoint(self, name: str, conn: Conn) -> None:
        self.reached(name).set()
        if name in conn.holds:
            await self._never.wait()

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.method == "POST" and request.url.path.endswith("/negotiate"):
            return await self._negotiate()
        conn = self.connections[self.negotiates - 1]
        if request.method == "GET":
            return await self._open_stream(conn)
        index = self._post_counts.get(id(conn), 0)
        self._post_counts[id(conn)] = index + 1
        self.posted.append(request.content)
        await self._checkpoint(f"post{index}", conn)
        if index in conn.post_errors:
            raise conn.post_errors[index]
        status = conn.post_statuses[index] if index < len(conn.post_statuses) else 202
        return _answer(status, conn.post_body, conn.post_headers)

    async def _negotiate(self) -> httpx.Response:
        self.negotiates += 1
        if self.negotiates > len(self.connections):
            return _answer(401, b"{}")
        conn = self.connections[self.negotiates - 1]
        await self._checkpoint("negotiate", conn)
        if conn.on_negotiate is not None:
            conn.on_negotiate()
        body = conn.negotiate_body
        if body is None:
            body = json.dumps({"connectionToken": conn.conn_id, "negotiateVersion": 1}).encode()
        return _answer(conn.negotiate_status, body, conn.negotiate_headers)

    async def _open_stream(self, conn: Conn) -> httpx.Response:
        self.stream_opens += 1
        await self._checkpoint("stream", conn)
        stream = FakeStream(conn.script if conn.stream_status == 200 else [])
        self.streams.append(stream)
        return httpx.Response(conn.stream_status, headers=conn.stream_headers, stream=stream)


@dataclass
class Sleeper:
    """One pending call of the manual sleep."""

    delay: float
    future: "asyncio.Future[None]"

    def release(self) -> None:
        if not self.future.done():
            self.future.set_result(None)


class ManualSleep:
    """A sleep that waits until the test releases it. It never waits on real time."""

    def __init__(self) -> None:
        self.delays: list[float] = []
        self.sleepers: list[Sleeper] = []
        self._arrivals: asyncio.Queue[Sleeper] = asyncio.Queue()

    async def __call__(self, delay: float) -> None:
        sleeper = Sleeper(delay, asyncio.get_running_loop().create_future())
        self.delays.append(delay)
        self.sleepers.append(sleeper)
        self._arrivals.put_nowait(sleeper)
        await sleeper.future

    async def arrived(self, delay: float | None = None) -> Sleeper:
        """Return the next call (with this delay, when given). The test bound is 200 calls."""
        for _ in range(200):
            async with asyncio.timeout(GUARD_S):
                sleeper = await self._arrivals.get()
            if delay is None or sleeper.delay == delay:
                return sleeper
        raise AssertionError(NO_SLEEP)

    @property
    def pending(self) -> int:
        return sum(1 for sleeper in self.sleepers if not sleeper.future.done())


class FakeClock:
    """A clock that moves only when the test moves it."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


_END = object()


class Collector:
    """Run `updates()` in a task. The test reads each event, or the error that ends the iterator."""

    def __init__(self, events: Any) -> None:
        self.queue: asyncio.Queue[Any] = asyncio.Queue()
        self.task = asyncio.create_task(self._run(events))

    async def _run(self, events: Any) -> None:
        try:
            async with contextlib.aclosing(events) as stream:
                async for event in stream:
                    self.queue.put_nowait(event)
        except FeedError as error:
            self.queue.put_nowait(error)
            return
        self.queue.put_nowait(_END)

    async def next(self) -> Any:
        """Return the next event. Raise the error that ended the iterator. Fail when the iterator ended."""
        async with asyncio.timeout(GUARD_S):
            item = await self.queue.get()
        if isinstance(item, Exception):
            raise item
        if item is _END:
            raise AssertionError(ENDED)
        return item

    async def stop(self) -> None:
        self.task.cancel()
        await asyncio.wait({self.task})
        if not self.task.cancelled():
            self.task.result()


async def settle() -> None:
    """Let the loop run the clean-up of async generators. The bound is 5 passes, and no time passes."""
    for _ in range(5):
        await asyncio.sleep(0)


def stream_is_closed_and_no_task_remains(fake: FakeFeed, sleep: ManualSleep) -> bool:
    return (
        all(stream.closed for stream in fake.streams)
        and asyncio.all_tasks() == {asyncio.current_task()}
        and sleep.pending == 0
    )


class Harness:
    """Build a client on a fake server with the manual sleep and the fake clock. It closes each HTTP client at exit."""

    def __init__(self) -> None:
        self.sleep = ManualSleep()
        self.clock = FakeClock()
        self._http_clients: list[httpx.AsyncClient] = []

    async def __aenter__(self) -> "Harness":
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        for http in self._http_clients:
            await http.aclose()

    def build(
        self, *connections: Conn, http_options: dict[str, Any] | None = None, **policy: Any
    ) -> tuple[FakeFeed, FeedClient]:
        """Build the client. `http_options` are for the caller's httpx client, and `policy` is for FeedPolicy."""
        fake = FakeFeed(*connections)
        http = httpx.AsyncClient(transport=fake.transport(), **(http_options or {}))
        self._http_clients.append(http)
        client = FeedClient(http, policy=FeedPolicy(**policy), sleep=self.sleep, clock=self.clock)
        return fake, client


async def wait_for_task(name: str) -> None:
    """Wait until the task whose coroutine has this name ends. A task that has ended already needs no wait. The guard fails the test and decides nothing."""
    tasks = [task for task in asyncio.all_tasks() if task.get_coro().__qualname__.endswith(name)]  # ty: ignore[unresolved-attribute] - a task always has a coroutine here
    assert len(tasks) <= 1, name
    if not tasks:
        return
    async with asyncio.timeout(GUARD_S):
        await asyncio.wait(tasks)
