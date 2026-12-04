"""FeedSource: a TickSource on the free live-timing feed. It holds no Textual import and no screen."""

import asyncio
import contextlib
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx

from pitwall.f1feed import FeedClient, FeedEvent, FeedPolicy
from pitwall.feedsource.mapping import (
    MapBook,
    book_from_state,
    change_events,
    drivers_from_state,
    snapshot_events,
    stints_from_state,
)
from pitwall.openf1.models import SessionDriver, Stint
from pitwall.openf1.replay import ReplayEvent, ReplayTick
from pitwall.textsafe import without_control

# A session name or type is cut to this many characters. It reaches the status line.
_MAX_NAME_CHARS = 64


@dataclass(frozen=True)
class FeedOptions:
    """The seams of a FeedSource. A test gives a transport, a sleep and a clock. A real run uses the defaults."""

    transport: httpx.AsyncBaseTransport | None = None
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    monotonic: Callable[[], float] = time.monotonic
    policy: FeedPolicy = field(default_factory=FeedPolicy)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _name(value: object) -> str | None:
    """Return a session name or type as plain text, or None for an empty or non-text value."""
    if not isinstance(value, str):
        return None
    return without_control(value[: _MAX_NAME_CHARS * 2]).strip()[:_MAX_NAME_CHARS] or None


class FeedSource:
    """A TickSource that reads the free feed and gives one ReplayTick for each feed event.

    One FeedSource owns one httpx client for the feed alone. It sets no login and no cookie. `ticks()` closes the
    client when it ends, when its task is cancelled, and when the caller closes the iterator.
    One FeedSource serves one `ticks()` call. The state fields below belong to that call, and only it changes them.
    """

    def __init__(self, options: FeedOptions = FeedOptions(), *, now: Callable[[], datetime] | None = None) -> None:  # noqa: B008 - FeedOptions is a frozen dataclass, so the shared default is safe
        self._options = options
        self._now = now or _utc_now
        self._book = MapBook({}, frozenset())
        self._last_change_at: datetime | None = None
        self._connection = 0
        self._driver_skips = 0
        self._stint_skips = 0
        self.drivers: tuple[SessionDriver, ...] = ()
        self.stints: tuple[Stint, ...] = ()
        self.session_name: str | None = None
        self.session_type: str | None = None
        self.data_head: datetime | None = None
        self.generation = 0
        self.restarts = 0
        self.stop: str | None = None
        self.notice: str | None = None
        self.skipped = 0

    def age_s(self, now: datetime) -> float | None:
        """Return the seconds since the last feed event of any kind, or None before the first one."""
        if self._last_change_at is None:
            return None
        return (now - self._last_change_at).total_seconds()

    def _refresh_people(self, event: FeedEvent) -> None:
        """Rebuild the drivers, the stints and the session names that the event may have changed."""
        topic = event.topic
        if event.kind == "snapshot" or topic == "DriverList":
            mapped = drivers_from_state(event.state)
            self.drivers, self._driver_skips = mapped.items, mapped.skipped
        if event.kind == "snapshot" or topic == "TimingAppData":
            stints = stints_from_state(event.state)
            self.stints, self._stint_skips = stints.items, stints.skipped
        if event.kind == "snapshot" or topic == "SessionInfo":
            info = event.state.topics.get("SessionInfo")
            info = info if isinstance(info, dict) else {}
            self.session_name, self.session_type = _name(info.get("Name")), _name(info.get("Type"))
        self.skipped = self._driver_skips + self._stint_skips

    def _note_connection(self, event: FeedEvent) -> None:
        """Count a new generation when the client reconnects. The first snapshot is generation 0."""
        if event.connection > self._connection:
            if self._connection:
                self.generation += 1
            self._connection = event.connection

    def _tick(self, index: int, event: FeedEvent) -> ReplayTick:
        now = self._now()
        self._last_change_at = now
        events: list[ReplayEvent]
        if event.kind == "snapshot":
            self._note_connection(event)
            playhead = now
            events = snapshot_events(event.state, now)
            self._book = book_from_state(event.state)
        else:
            # A change always has a time stamp. The client refuses a record without one.
            playhead = event.timestamp or now
            self._book, events = change_events(self._book, event)
        self._refresh_people(event)
        self.data_head = playhead
        return ReplayTick(index, playhead, tuple(events))

    async def ticks(self) -> AsyncGenerator[ReplayTick]:
        """Yield one tick for each feed event, with `index` 0, 1, 2 and so on.

        Bound: the loop ends with the stream of the client, which raises after its own bounds.
        """
        index = 0
        options = self._options
        async with httpx.AsyncClient(transport=options.transport) as http:
            client = FeedClient(http, policy=options.policy, sleep=options.sleep, clock=options.monotonic)
            async with contextlib.aclosing(client.updates()) as events:
                async for event in events:
                    yield self._tick(index, event)
                    index += 1
