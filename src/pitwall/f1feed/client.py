"""The free F1 live-timing feed client: negotiate, open the stream, and yield merged events."""

import asyncio
import contextlib
import dataclasses
import json
import math
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from datetime import datetime
from typing import Any, Literal, cast

import httpx

from pitwall import __version__
from pitwall.f1feed.errors import (
    BAD_CODING,
    BAD_RECORD,
    BAD_TIMESTAMP,
    BAD_UTF8,
    NO_CONNECTION_ID,
    SERVER_ERROR,
    FeedDroppedError,
    FeedError,
    FeedProtocolError,
    FeedRefusedError,
    FeedTooLargeError,
)
from pitwall.f1feed.limits import MAX_ANSWER_BYTES
from pitwall.f1feed.merge import FeedState, apply_change, start_state
from pitwall.f1feed.records import parse_record
from pitwall.f1feed.stream import iter_records
from pitwall.http_cap import BAD_REDIRECT_ERRORS, read_capped

BASE_URL = "https://livetiming.formula1.com/signalrcore"
# The 14 topics that send data without a login, and LapCount. CarData.z, Position.z and ChampionshipPrediction send
# nothing free, and a .z topic holds zlib data, which is a decompression risk.
DEFAULT_TOPICS = (
    "Heartbeat",
    "ExtrapolatedClock",
    "TopThree",
    "TimingStats",
    "TimingAppData",
    "WeatherData",
    "TrackStatus",
    "DriverList",
    "RaceControlMessages",
    "SessionInfo",
    "SessionData",
    "LapCount",
    "TimingData",
    "TeamRadio",
    "PitLaneTimeCollection",
)
# A retry can change the result for these statuses. Every other status outside 2xx is a refusal.
_TRANSIENT_STATUSES = frozenset({429, 500, 502, 503, 504})
# A stream answer may name these codings: none, or identity.
_IDENTITY_CODINGS = frozenset({"", "identity"})
_TYPE_INVOCATION = 1
_TYPE_COMPLETION = 3
_TYPE_PING = 6
_TYPE_CLOSE = 7
# The Subscribe call that the client sends has this invocation id, so the server answers the snapshot with it.
_INVOCATION_ID = "0"
RECORD_SEPARATOR = "\x1e"
PING = '{"type":6}' + RECORD_SEPARATOR
HANDSHAKE = '{"protocol":"json","version":1}' + RECORD_SEPARATOR


# FeedPolicy checks these fields at its door (U5). A count is an int of 1 or more. A time is a finite number above 0.
_COUNT_FIELDS = ("max_attempts", "max_pings", "max_connections")
_SECONDS_FIELDS = (
    "answer_deadline_s",
    "healthy_after_s",
    "backoff_base_s",
    "backoff_cap_s",
    "outage_timeout_s",
    "ping_interval_s",
    "connect_timeout_s",
    "read_timeout_s",
)
_BAD_COUNT = "FeedPolicy.{name} must be an integer of 1 or more"
_BAD_SECONDS = "FeedPolicy.{name} must be a finite number of seconds above 0"
_BAD_BACKOFF = "FeedPolicy.backoff_base_s must be at most backoff_cap_s"


@dataclasses.dataclass(frozen=True)
class FeedPolicy:
    """The bounds of the reconnect loop, the ping loop and the timeouts.

    Raise ValueError for a count under 1, for a time that is not finite or not above 0, and for a backoff base
    over the backoff cap. A bool is not a count and not a time.

    A connection is healthy when it delivered its snapshot and stayed open for `healthy_after_s` more. Only a
    healthy connection resets the failure count and the outage deadline. One `updates()` call opens at most
    `max_connections` connections. Each negotiate and each POST gets its status and its capped body within
    `answer_deadline_s`, or the attempt fails like a transport error.
    """

    max_attempts: int = 5
    backoff_base_s: float = 2.0
    backoff_cap_s: float = 30.0
    outage_timeout_s: float = 120.0
    ping_interval_s: float = 10.0
    max_pings: int = 8_640
    connect_timeout_s: float = 20.0
    read_timeout_s: float = 60.0
    healthy_after_s: float = 60.0
    max_connections: int = 1_000
    answer_deadline_s: float = 30.0

    def __post_init__(self) -> None:
        for name in _COUNT_FIELDS:
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(_BAD_COUNT.format(name=name))
        for name in _SECONDS_FIELDS:
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError(_BAD_SECONDS.format(name=name))
        if self.backoff_base_s > self.backoff_cap_s:
            raise ValueError(_BAD_BACKOFF)


@dataclasses.dataclass(frozen=True)
class FeedEvent:
    """One event of the feed. A snapshot holds the whole state. A change holds the topic, the change and its time."""

    kind: Literal["snapshot", "change"]
    connection: int
    topic: str | None
    change: Any
    timestamp: datetime | None
    state: FeedState


class _ConnectionLost(Exception):
    """The connection ended, and the reconnect rules decide what happens next."""


def _check_status(status: int) -> None:
    """Return for a 2xx status. Raise _ConnectionLost for a transient status and FeedRefusedError for any other."""
    if 200 <= status < 300:
        return
    if status in _TRANSIENT_STATUSES:
        raise _ConnectionLost
    raise FeedRefusedError(status)


def _subscribe_message(topics: Sequence[str]) -> str:
    call = {"type": 1, "invocationId": _INVOCATION_ID, "target": "Subscribe", "arguments": [list(topics)]}
    return json.dumps(call, separators=(",", ":")) + RECORD_SEPARATOR


def _check_ping(ping: "asyncio.Task[None]") -> None:
    """Raise _ConnectionLost when the ping task failed or used all its pings. Return while the task runs."""
    if not ping.done():
        return
    ping.result()
    raise _ConnectionLost


async def _stop_task(task: "asyncio.Task[None]") -> None:
    """Cancel a task and wait until it ends. The wait raises nothing for the task, so a cancel cannot leave it behind."""
    task.cancel()
    await asyncio.wait({task})
    if not task.cancelled():
        # A ping that failed is already handled by the reader, so the reader or this call retrieves its error once.
        task.exception()


async def _chunks(response: httpx.Response, ping: "asyncio.Task[None]") -> AsyncGenerator[bytes]:
    """Yield the decoded chunks of the stream. A decode failure becomes FeedProtocolError.

    The ping task is checked after each chunk, so a failed ping ends the connection at the next chunk.
    """
    # httpx declares an AsyncIterator, and the object is an async generator that has aclose().
    decoded = cast(AsyncGenerator[bytes], response.aiter_bytes())
    undecodable = False
    try:
        async with contextlib.aclosing(decoded) as stream:
            async for chunk in stream:
                _check_ping(ping)
                yield chunk
    except httpx.DecodingError:
        undecodable = True
    # The raise is after the except block, so the error holds no context.
    if undecodable:
        raise FeedProtocolError(BAD_CODING)


async def _read_capped_or_none(response: httpx.Response, request: httpx.Request) -> tuple[httpx.Response, bool] | None:
    """Return read_capped(...), or None when the content encoding is refused. A caller raises after this returns."""
    try:
        return await read_capped(response, MAX_ANSWER_BYTES, request)
    except httpx.DecodingError:
        return None


def _has_content_coding(response: httpx.Response) -> bool:
    """Return True when the response has a Content-Encoding other than identity. The stream asks for identity.

    The feed needs no compression, and a compressed stream gives a decoded size that no byte cap on the wire bounds.
    """
    values = [
        value.strip().lower() for line in response.headers.get_list("content-encoding") for value in line.split(",")
    ]
    return any(value not in _IDENTITY_CODINGS for value in values)


def _parse_timestamp(value: Any) -> datetime:
    """Return the aware time of a change. Python 3.13 reads 0 to 7 fraction digits."""
    stamp: datetime | None
    try:
        stamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        stamp = None
    # The raise is after the except block, so the error holds no context (the context would hold the text).
    if stamp is None or stamp.tzinfo is None:
        raise FeedProtocolError(BAD_TIMESTAMP)
    return stamp


@dataclasses.dataclass
class _Reading:
    """What one connection has read so far. Only _interpret and the read loop change it."""

    topics: Sequence[str]
    number: int
    state: FeedState | None = None
    dropped_early: int = 0


@dataclasses.dataclass
class _Outcome:
    """The time of the snapshot of one connection (None while it gave none). The session sets it."""

    snapshot_at: float | None = None

    def is_healthy(self, now: float, healthy_after_s: float) -> bool:
        """Return True when the connection gave its snapshot and has stayed open for healthy_after_s since then."""
        return self.snapshot_at is not None and now - self.snapshot_at >= healthy_after_s


def _snapshot_event(record: dict[str, Any], reading: _Reading) -> FeedEvent:
    """Return the snapshot event of the first completion of the connection (invocation id "0").

    A feed record that came before the snapshot is counted in the dropped count of the state.
    """
    if "error" in record:
        raise FeedProtocolError(SERVER_ERROR)
    result = record.get("result")
    if reading.state is not None or record.get("invocationId") != _INVOCATION_ID or not isinstance(result, dict):
        raise FeedProtocolError(BAD_RECORD)
    state = dataclasses.replace(start_state(result, reading.topics), dropped=reading.dropped_early)
    return FeedEvent("snapshot", reading.number, None, result, None, state)


def _change_event(record: dict[str, Any], reading: _Reading) -> FeedEvent | None:
    """Return the change event of a feed record, or None for a record with another target or one before the snapshot."""
    if record.get("target") != "feed":
        return None
    if reading.state is None:
        # The state exists only after the snapshot, so an early change has nothing to merge into. It is counted.
        reading.dropped_early += 1
        return None
    arguments = record.get("arguments")
    if not isinstance(arguments, list) or len(arguments) != 3 or not isinstance(arguments[0], str):
        raise FeedProtocolError(BAD_RECORD)
    topic, change, stamp = arguments
    timestamp = _parse_timestamp(stamp)
    return FeedEvent("change", reading.number, topic, change, timestamp, apply_change(reading.state, topic, change))


def _interpret(record: dict[str, Any], reading: _Reading) -> FeedEvent | None:
    """Return the event of one record, or None for a record that gives no event (a ping or an empty answer)."""
    if "type" not in record:
        if "error" in record:
            raise FeedProtocolError(SERVER_ERROR)
        if record:
            raise FeedProtocolError(BAD_RECORD)
        return None
    kind = record["type"]
    # JSON true equals 1 and 6.0 equals 6 in Python, so only the exact type int is a record type.
    if type(kind) is not int:
        raise FeedProtocolError(BAD_RECORD)
    if kind == _TYPE_PING:
        return None
    if kind == _TYPE_CLOSE:
        raise _ConnectionLost
    if kind == _TYPE_COMPLETION:
        return _snapshot_event(record, reading)
    if kind == _TYPE_INVOCATION:
        return _change_event(record, reading)
    raise FeedProtocolError(BAD_RECORD)


class FeedClient:
    """Read the free F1 live-timing feed.

    The caller gives FeedClient an `httpx.AsyncClient` of its own, shared with no other source, and owns it.
    FeedClient sends no login header and no cookie of that client, it follows no redirect, and it keeps the
    cookies that the feed host sets within one connection in a jar of its own. (httpx also stores them in the
    jar of the client, unless that jar keeps no cookie. FeedClient never sends that jar.)
    The caller runs `async with contextlib.aclosing(client.updates()) as events`.
    A caller that does not use aclosing leaves the clean-up to the garbage collector.
    """

    def __init__(
        self,
        http: httpx.AsyncClient,
        *,
        topics: Sequence[str] = DEFAULT_TOPICS,
        policy: FeedPolicy = FeedPolicy(),  # noqa: B008 - the policy is a frozen dataclass, so the shared default is safe
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._http = http
        self._topics = tuple(topics)
        self._policy = policy
        self._sleep = sleep
        self._clock = clock

    def _request(self, method: str, jar: httpx.Cookies, **kwargs: Any) -> httpx.Request:
        """Build a request of one connection. It carries the cookies of that connection and no login header.

        httpx writes a cookie as ASCII only. So with a cookie outside ASCII the connection cannot go on, and it is lost.
        """
        headers = {"User-Agent": f"pitwall/{__version__}", **kwargs.pop("headers", {})}
        try:
            request = self._http.build_request(method, **kwargs, headers=headers)
            # build_request merges the defaults of the caller's client. The Authorization header and the Cookie header
            # of that client must not reach the feed host, so both go. The jar of the connection then sets the Cookie.
            request.headers.pop("authorization", None)
            request.headers.pop("cookie", None)
            jar.set_cookie_header(request)
        except UnicodeEncodeError:
            raise _ConnectionLost from None
        return request

    async def _send(self, request: httpx.Request, jar: httpx.Cookies) -> httpx.Response:
        """Send a request with no auth and no redirect, and keep the cookies of the answer in the jar of the connection.

        A redirect to a target that httpx cannot use is a lost connection, so the reconnect rules apply.
        """
        try:
            response = await self._http.send(request, stream=True, auth=None, follow_redirects=False)
        except BAD_REDIRECT_ERRORS:
            raise _ConnectionLost from None
        jar.extract_cookies(response)
        return response

    async def _read_answer(self, request: httpx.Request, jar: httpx.Cookies) -> httpx.Response:
        """Send a request and read its answer with a size cap. Raise a typed error for a bad status or answer."""
        response = await self._send(request, jar)
        capped = await _read_capped_or_none(response, request)
        if capped is None:
            raise FeedProtocolError(BAD_CODING)
        answer, over = capped
        _check_status(answer.status_code)
        if over:
            raise FeedTooLargeError
        return answer

    async def _send_capped(self, request: httpx.Request, jar: httpx.Cookies) -> httpx.Response:
        """Return the answer to a negotiate or a POST. The status and the capped body come within answer_deadline_s.

        Past the deadline the attempt fails like a transport error (_ConnectionLost), and the reconnect rules apply.
        """
        try:
            async with asyncio.timeout(self._policy.answer_deadline_s):
                return await self._read_answer(request, jar)
        except TimeoutError:
            # The deadline ended the wait. The raise below is outside this block, so the error holds no context.
            pass
        raise _ConnectionLost

    async def _negotiate(self, jar: httpx.Cookies) -> str:
        """Return the connection id that the server gives."""
        timeout = httpx.Timeout(self._policy.connect_timeout_s)
        request = self._request(
            "POST", jar, url=f"{BASE_URL}/negotiate", params={"negotiateVersion": "1"}, timeout=timeout
        )
        answer = await self._send_capped(request, jar)
        text: str | None
        try:
            text = answer.content.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        if text is None:
            raise FeedProtocolError(BAD_UTF8)
        token = parse_record(text).get("connectionToken")
        if not isinstance(token, str) or not token:
            raise FeedProtocolError(NO_CONNECTION_ID)
        return token

    async def _open_stream(self, token: str, jar: httpx.Cookies) -> httpx.Response:
        """Open the event stream. The caller closes the response."""
        timeout = httpx.Timeout(self._policy.connect_timeout_s, read=self._policy.read_timeout_s)
        request = self._request(
            "GET",
            jar,
            url=BASE_URL,
            params={"id": token},
            headers={"Accept": "text/event-stream", "Accept-Encoding": "identity"},
            timeout=timeout,
        )
        response = await self._send(request, jar)
        try:
            if _has_content_coding(response):
                raise FeedProtocolError(BAD_CODING)
            _check_status(response.status_code)
        except (FeedError, _ConnectionLost):
            await response.aclose()
            raise
        return response

    async def _post(self, token: str, body: str, jar: httpx.Cookies) -> None:
        """Send one protocol message on the connection. Raise a typed error for a bad status or answer."""
        timeout = httpx.Timeout(self._policy.connect_timeout_s)
        request = self._request(
            "POST",
            jar,
            url=BASE_URL,
            params={"id": token},
            content=body.encode(),
            headers={"Content-Type": "text/plain;charset=UTF-8"},
            timeout=timeout,
        )
        await self._send_capped(request, jar)

    async def _ping_loop(self, token: str, jar: httpx.Cookies) -> None:
        """Send a ping for each interval. A failed ping raises _ConnectionLost.

        Bound: the loop runs max_pings times, and each pass waits one interval.
        """
        for _ in range(self._policy.max_pings):
            await self._sleep(self._policy.ping_interval_s)
            try:
                await self._post(token, PING, jar)
            except (FeedError, httpx.HTTPError, OSError):
                raise _ConnectionLost from None

    async def _session(self, number: int, outcome: _Outcome) -> AsyncGenerator[FeedEvent]:
        """Run one connection: negotiate, open the stream, send the handshake and Subscribe, then yield events.

        Bound: the read loop ends with the stream. The exit stack stops the ping task and closes the response on each exit.
        """
        # The jar starts empty on each connection, so it holds only the cookies that the feed host sets in this one.
        jar = httpx.Cookies()
        token = await self._negotiate(jar)
        async with contextlib.AsyncExitStack() as stack:
            response = await self._open_stream(token, jar)
            stack.push_async_callback(response.aclose)
            await self._post(token, HANDSHAKE, jar)
            await self._post(token, _subscribe_message(self._topics), jar)
            ping = asyncio.create_task(self._ping_loop(token, jar))
            stack.push_async_callback(_stop_task, ping)
            chunks = await stack.enter_async_context(contextlib.aclosing(_chunks(response, ping)))
            records = await stack.enter_async_context(contextlib.aclosing(iter_records(chunks)))
            reading = _Reading(self._topics, number)
            async for record in records:
                event = _interpret(record, reading)
                if event is not None:
                    reading.state = event.state
                    if event.kind == "snapshot":
                        outcome.snapshot_at = self._clock()
                    yield event

    def _backoff(self, failures: int) -> float:
        """Return the wait after the given number of failures in a row: the base doubles up to the cap."""
        return min(self._policy.backoff_base_s * 2 ** max(failures - 1, 0), self._policy.backoff_cap_s)

    async def updates(self) -> AsyncGenerator[FeedEvent]:
        """Yield the events of the feed, and reconnect when a connection ends.

        The caller runs `async with contextlib.aclosing(client.updates()) as events`. A caller that does not
        use aclosing leaves the clean-up of the stream and the ping task to the garbage collector.
        A refusal, a protocol error and a size error end the iterator at once, with no retry.
        Every other loss of the connection starts a new negotiate and gives a new snapshot event. The iterator
        raises FeedDroppedError after max_attempts failed attempts in a row, when the next wait would pass the
        outage deadline, or after max_connections connections. A connection that gave a snapshot and stayed open
        for healthy_after_s after it resets both bounds. A shorter one counts as a failure. The error holds the
        number of failed attempts in a row, which is 0 when a run of healthy connections used max_connections.
        """
        policy = self._policy
        failures = 0
        connections = 0
        deadline = self._clock() + policy.outage_timeout_s
        # Bound: this is the service loop of the client. It makes at most max_connections passes. Within them,
        # at most max_attempts passes in a row fail, and a failing run ends at the outage deadline. A healthy
        # pass lasts healthy_after_s, and a pass waits backoff_base_s at least, so a flapping server is slow too.
        for passes in range(1, policy.max_connections + 1):
            outcome = _Outcome()
            try:
                async with contextlib.aclosing(self._session(connections + 1, outcome)) as session:
                    async for event in session:
                        if event.kind == "snapshot":
                            connections += 1
                        yield event
            except (_ConnectionLost, httpx.TransportError, OSError):
                # A lost connection is the expected end of a session. The bounds below decide whether to retry.
                pass
            healthy = outcome.is_healthy(self._clock(), policy.healthy_after_s)
            failures = 0 if healthy else failures + 1
            if healthy:
                deadline = self._clock() + policy.outage_timeout_s
            wait = policy.backoff_base_s if healthy else self._backoff(failures)
            if failures >= policy.max_attempts or passes == policy.max_connections:
                break
            if self._clock() + wait > deadline:
                break
            await self._sleep(wait)
        raise FeedDroppedError(failures)
