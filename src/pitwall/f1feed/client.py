"""The free F1 live-timing feed client: negotiate, open the stream, and yield merged events."""

import asyncio
import dataclasses
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from datetime import datetime
from typing import Any, Literal

import httpx

from pitwall import __version__
from pitwall.f1feed.errors import (
    BAD_CODING,
    BAD_UTF8,
    NO_CONNECTION_ID,
    FeedProtocolError,
    FeedRefusedError,
    FeedTooLargeError,
)
from pitwall.f1feed.limits import MAX_ANSWER_BYTES
from pitwall.f1feed.merge import FeedState
from pitwall.f1feed.records import parse_record
from pitwall.http_cap import read_capped, require_bounded_coding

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


@dataclasses.dataclass(frozen=True)
class FeedPolicy:
    """The bounds of the reconnect loop, the ping loop and the timeouts."""

    max_attempts: int = 5
    backoff_base_s: float = 2.0
    backoff_cap_s: float = 30.0
    outage_timeout_s: float = 120.0
    ping_interval_s: float = 10.0
    max_pings: int = 8_640
    connect_timeout_s: float = 20.0
    read_timeout_s: float = 60.0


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


class FeedClient:
    """Read the free F1 live-timing feed.

    The caller owns the httpx client and runs `async with contextlib.aclosing(client.updates()) as events`.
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

    def _request(self, method: str, **kwargs: Any) -> httpx.Request:
        headers = {"User-Agent": f"pitwall/{__version__}", **kwargs.pop("headers", {})}
        return self._http.build_request(method, **kwargs, headers=headers)

    async def _send_capped(self, request: httpx.Request) -> httpx.Response:
        """Send a request and read its answer with a size cap. Raise a typed error for a bad status or answer."""
        response = await self._http.send(request, stream=True)
        try:
            answer, over = await read_capped(response, MAX_ANSWER_BYTES, request)
        except httpx.DecodingError:
            raise FeedProtocolError(BAD_CODING) from None
        _check_status(answer.status_code)
        if over:
            raise FeedTooLargeError
        return answer

    async def _negotiate(self) -> str:
        """Return the connection id that the server gives."""
        timeout = httpx.Timeout(self._policy.connect_timeout_s)
        request = self._request("POST", url=f"{BASE_URL}/negotiate", params={"negotiateVersion": "1"}, timeout=timeout)
        answer = await self._send_capped(request)
        try:
            text = answer.content.decode("utf-8")
        except UnicodeDecodeError:
            raise FeedProtocolError(BAD_UTF8) from None
        token = parse_record(text).get("connectionToken")
        if not isinstance(token, str) or not token:
            raise FeedProtocolError(NO_CONNECTION_ID)
        return token

    async def _open_stream(self, token: str) -> httpx.Response:
        """Open the event stream. The caller closes the response."""
        timeout = httpx.Timeout(self._policy.connect_timeout_s, read=self._policy.read_timeout_s)
        request = self._request(
            "GET", url=BASE_URL, params={"id": token}, headers={"Accept": "text/event-stream"}, timeout=timeout
        )
        response = await self._http.send(request, stream=True)
        try:
            require_bounded_coding(response, request)
            _check_status(response.status_code)
        except httpx.DecodingError:
            await response.aclose()
            raise FeedProtocolError(BAD_CODING) from None
        except (FeedRefusedError, _ConnectionLost):
            await response.aclose()
            raise
        return response

    async def updates(self) -> AsyncIterator[FeedEvent]:
        """Yield the events of one connection. The step ends when the stream opens."""
        token = await self._negotiate()
        response = await self._open_stream(token)
        await response.aclose()
        return
        yield
