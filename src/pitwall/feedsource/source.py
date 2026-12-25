"""FeedSource: a TickSource on the free live-timing feed. It holds no Textual import and no screen."""

import asyncio
import contextlib
import dataclasses
import math
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

import httpx

from pitwall.f1feed import (
    FeedClient,
    FeedDroppedError,
    FeedEvent,
    FeedPolicy,
    FeedProtocolError,
    FeedRefusedError,
    FeedTooLargeError,
)
from pitwall.f1feed.errors import BAD_TIMESTAMP
from pitwall.feedsource.livemap import LiveMap, circuit_key_of, circuit_of
from pitwall.feedsource.mapping import (
    MapBook,
    book_from_state,
    change_events,
    drivers_from_state,
    heartbeat_of,
    is_key_frame,
    kind_of,
    rebase_timing,
    session_key_of,
    snapshot_events,
    stints_from_state,
)
from pitwall.feedsource.notices import RESTARTING, notice_for
from pitwall.http_cap import no_cookies
from pitwall.openf1.models import MAX_DATE_YEAR, MIN_DATE_YEAR, SessionDriver, Stint
from pitwall.openf1.replay import ReplayEvent, ReplayTick
from pitwall.textsafe import clean_text
from pitwall.trackmodel import MapPoint, TrackModel, TrackProblem, load_shipped

# A snapshot heartbeat seeds the map clock only when it is within this many seconds of the wall clock. The free feed
# sends a stale heartbeat in a snapshot before a session starts (recordings: 6,688 s and 71,110 s old), and a stale
# seed would make the clock lag until it caught up at MAX_CLOCK_STEP_S for each change.
MAP_SEED_TOLERANCE_S = 600.0

# After a session switch the TimingData of the old session stays in the merged state until a key frame replaces it.
# A TimingData change that comes before the key frame is held. If no key frame comes within this many seconds of the
# stamps, the next TimingData change ends the hold, and the book is rebuilt from the merged state.
KEY_FRAME_WAIT_S = 60.0

# A session name or type and a circuit name are cut to this many characters. They reach the status line and the map
# caption.
_MAX_NAME_CHARS = 64


_BAD_RESTART_COUNT = "RestartPolicy.{name} must be an integer of 1 or more"
_BAD_RESTART_SECONDS = "RestartPolicy.{name} must be a finite number of seconds above 0"
_BAD_RESTART_BACKOFF = "RestartPolicy.backoff_base_s must be at most backoff_cap_s"
_BAD_OPTIONS = "FeedOptions needs a FeedPolicy, a RestartPolicy, and a callable sleep and a callable monotonic"
_BAD_TRACKS = "FeedOptions.tracks must be a callable that takes a circuit key"


@dataclass(frozen=True)
class RestartPolicy:
    """The bounds of the restart after a protocol error.

    A restart opens a new connection and so a new snapshot. At most `max_in_a_row` restarts follow each other,
    and at most `max_total` restarts happen in one `ticks()` call. A connection that runs `healthy_after_s`
    after its snapshot resets the count in a row. The wait before restart k in a row is backoff_base_s * 2 ** (k - 1),
    up to backoff_cap_s.

    Raise ValueError for a count under 1, for a time that is not finite or not above 0, and for a base over the cap.
    """

    max_in_a_row: int = 3
    max_total: int = 20
    backoff_base_s: float = 2.0
    backoff_cap_s: float = 8.0
    healthy_after_s: float = 300.0

    def __post_init__(self) -> None:
        for name in ("max_in_a_row", "max_total"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(_BAD_RESTART_COUNT.format(name=name))
        for name in ("backoff_base_s", "backoff_cap_s", "healthy_after_s"):
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError(_BAD_RESTART_SECONDS.format(name=name))
        if self.backoff_base_s > self.backoff_cap_s:
            raise ValueError(_BAD_RESTART_BACKOFF)

    def wait_s(self, in_a_row: int) -> float:
        """Return the wait before restart number `in_a_row` of a run: the base doubles up to the cap."""
        return min(self.backoff_base_s * 2 ** max(in_a_row - 1, 0), self.backoff_cap_s)


@dataclass(frozen=True)
class FeedOptions:
    """The seams of a FeedSource. A test gives a transport, a sleep and a clock. A real run uses the defaults.

    `tracks` loads the track of a circuit key. The default reads the files that the wheel ships.

    Raise ValueError when `policy` is no FeedPolicy, `restart` is no RestartPolicy, or a sleep, a clock or the
    track loader is not callable.
    """

    transport: httpx.AsyncBaseTransport | None = None
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    monotonic: Callable[[], float] = time.monotonic
    policy: FeedPolicy = field(default_factory=FeedPolicy)
    restart: RestartPolicy = field(default_factory=RestartPolicy)
    tracks: Callable[[int], TrackModel | TrackProblem] = load_shipped

    def __post_init__(self) -> None:
        valid = (
            isinstance(self.policy, FeedPolicy)
            and isinstance(self.restart, RestartPolicy)
            and callable(self.sleep)
            and callable(self.monotonic)
        )
        if not valid:
            raise ValueError(_BAD_OPTIONS)
        if not callable(self.tracks):
            raise ValueError(_BAD_TRACKS)  # noqa: TRY004 - the contract of FeedOptions is ValueError for every bad option


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _name(value: object) -> str | None:
    """Return a session name, a session type or a circuit name as plain text on one line, or None for an empty or
    non-text value.

    Each run of white space (the set of `str.split`) folds to one space before the control characters leave, so a
    line break cannot add a row to the status line. White space and controls at the start do not count toward the cap.
    """
    return clean_text(value, _MAX_NAME_CHARS, fold=True)


def _utc_stamp(stamp: datetime) -> datetime | None:
    """Return an aware time as UTC, or None when it cannot convert or its UTC year is outside the model limits.

    Invariant: a time outside MIN_DATE_YEAR to MAX_DATE_YEAR would overflow the UTC arithmetic of the screen.
    """
    try:
        utc = stamp.astimezone(UTC)
    except OverflowError:
        return None
    return utc if MIN_DATE_YEAR <= utc.year <= MAX_DATE_YEAR else None


class FeedSource:
    """A TickSource that reads the free feed and gives one ReplayTick for each feed event.

    One FeedSource owns one httpx client for the feed alone. It sets no login and no cookie. `ticks()` closes the
    client when it ends, when its task is cancelled, and when the caller closes the iterator.
    One FeedSource serves one `ticks()` call. The state fields below belong to that call, and only it changes them.
    """

    def __init__(self, options: FeedOptions = FeedOptions(), *, now: Callable[[], datetime] | None = None) -> None:  # noqa: B008 - FeedOptions is a frozen dataclass, so the shared default is safe
        self._options = options
        self._now = now or _utc_now
        self._book = MapBook({}, {})
        self._map = LiveMap.empty()
        self._last_change_at: datetime | None = None
        self._connection = 0
        self._index = 0
        self._in_a_row = 0
        self._snapshot_at: float | None = None
        # The last SessionInfo.Key of this connection that was an int, or None before the first one.
        self._session_key: int | None = None
        # True after a switch until the next snapshot: the names then come from the changes alone.
        self._names_from_change = False
        # The kind of the session type that the names hold, so the row reader and `session_type` always agree.
        self._kind: Literal["practice", "race"] = "practice"
        # The circuit key of the last SessionInfo. Another key with no name clears `circuit_name`.
        self._circuit_key: int | None = None
        # The stamp of the last switch while no key frame of the new TimingData has come, else None.
        self._timing_hold: datetime | None = None
        self._driver_skips = 0
        self._stint_skips = 0
        self.drivers: tuple[SessionDriver, ...] = ()
        self.stints: tuple[Stint, ...] = ()
        self.session_name: str | None = None
        self.session_type: str | None = None
        self.circuit_name: str | None = None
        self.data_head: datetime | None = None
        self.generation = 0
        self.restarts = 0
        self.stop: str | None = None
        # The text of each restart, in order. Bound: one text for each counted restart, so at most RestartPolicy.max_total.
        self.restart_notices: list[str] = []
        self.skipped = 0

    def age_s(self, now: datetime) -> float | None:
        """Return the seconds since the last feed event of any kind, or None before the first one."""
        if self._last_change_at is None:
            return None
        return (now - self._last_change_at).total_seconds()

    @property
    def map_track(self) -> TrackModel | None:
        """The track of the circuit of the snapshot, or None when there is none."""
        return self._map.track

    @property
    def map_text(self) -> str | None:
        """The fixed text that says why the map does not work, or None."""
        return self._map.text

    def markers(self) -> dict[int, MapPoint]:
        """Return the estimated point on the outline of each driver, at the time of the latest feed change."""
        return self._map.markers()

    def _refresh_people(self, event: FeedEvent, switched: bool = False) -> None:
        """Rebuild the drivers, the stints, the session names and the circuit name that the event may have changed.

        A switch takes the names from the change alone, so a change with no name clears the name of the old session.
        """
        topic = event.topic
        if event.kind == "snapshot" or topic == "DriverList":
            mapped = drivers_from_state(event.state)
            self.drivers, self._driver_skips = mapped.items, mapped.skipped
        if event.kind == "snapshot" or topic == "TimingAppData":
            stints = stints_from_state(event.state)
            self.stints, self._stint_skips = stints.items, stints.skipped
        if event.kind == "snapshot" or topic == "SessionInfo":
            self._refresh_names(event, switched)
            self._refresh_circuit(event, switched)
        self.skipped = self._driver_skips + self._stint_skips

    def _refresh_names(self, event: FeedEvent, switched: bool) -> None:
        """Set the session name and type. A snapshot reads the merged SessionInfo.

        A switch reads the change alone, and each later SessionInfo change sets a field only when the change holds its
        key, until the next snapshot. The merged state keeps the names of the old session, so it is never read then.
        """
        if event.kind == "snapshot":
            self._names_from_change = False
        elif switched:
            self._names_from_change = True
        if not self._names_from_change:
            info = event.state.topics.get("SessionInfo")
            info = info if isinstance(info, dict) else {}
            self.session_name, self.session_type = _name(info.get("Name")), _name(info.get("Type"))
            self._kind = kind_of(self.session_type)
            return
        change = event.change if isinstance(event.change, dict) else {}
        if switched or "Name" in change:
            self.session_name = _name(change.get("Name"))
        if switched or "Type" in change:
            self.session_type = _name(change.get("Type"))
            self._kind = kind_of(self.session_type)

    def _refresh_circuit(self, event: FeedEvent, switched: bool) -> None:
        """Set the circuit name from the merged SessionInfo of a snapshot, or of a change that holds the name.

        Each other change keeps the name, but a switch, another circuit key and a merged state with no name clear it.
        The merged state can still hold the name of the old circuit then. So a cleared name stays empty until the feed
        sends a name again.
        """
        key = circuit_key_of(event.state)
        name = _name(circuit_of(event.state.topics.get("SessionInfo")).get("ShortName"))
        if event.kind == "snapshot" or "ShortName" in circuit_of(event.change):
            self.circuit_name = name
        elif switched or key != self._circuit_key or name is None:
            self.circuit_name = None
        self._circuit_key = key

    def _note_connection(self, event: FeedEvent) -> None:
        """Count a new generation when the client reconnects. The first snapshot is generation 0.

        A reconnect is no restart of the source, so it adds no text to `restart_notices`.
        """
        if event.connection > self._connection:
            if self._connection:
                self.generation += 1
            self._connection = event.connection

    def _note_session_key(self, event: FeedEvent, now: datetime, stamp: datetime) -> bool:
        """Follow SessionInfo.Key. A key that differs from the known key is a session switch.

        A snapshot sets the known key. A change with no valid key, or the first valid key, is no switch. A switch starts a
        new generation (the screen then drops its folded state), resets the pit rows of the book (the only reset of a pit count), holds the TimingData changes until the key
        frame of the new session, and opens the map again from the merged state, which clears the crossings of the old session.
        The loader runs at most once for one change, because `observe` finds the map already at the new circuit key.
        Return True for a switch.
        """
        key = session_key_of(event.state)
        if event.kind == "snapshot":
            self._session_key = key
            return False
        if event.topic != "SessionInfo" or key is None:
            return False
        known, self._session_key = self._session_key, key
        if known is not None and known != key:
            self.generation += 1
            self._book = MapBook({}, self._book.messages)
            self._timing_hold = stamp
            self._map = LiveMap.open(event.state, self._options.tracks, self._map_seed(event, now))
        return known is not None and known != key

    @staticmethod
    def _heartbeat_head(event: FeedEvent) -> datetime | None:
        """Return the UTC heartbeat of a snapshot when its year is inside the model limits, else None."""
        heartbeat = heartbeat_of(event.state)
        return None if heartbeat is None else _utc_stamp(heartbeat)

    def _change(self, event: FeedEvent, playhead: datetime) -> tuple[MapBook, list[ReplayEvent]]:
        """Return the book and the events of a change. After a switch the TimingData waits for its key frame.

        The key frame (or a change after KEY_FRAME_WAIT_S seconds of stamps with no key frame) replaces the rows with
        the merged state and sets the base line of the pit counts. Before it, a TimingData change gives no event and no
        row, because the merged state still holds the lines of the old session.
        """
        hold = self._timing_hold
        if hold is None or event.topic != "TimingData":
            return change_events(self._book, dataclasses.replace(event, timestamp=playhead), self._kind)
        if is_key_frame(event.change) or (playhead - hold).total_seconds() > KEY_FRAME_WAIT_S:
            self._timing_hold = None
            return rebase_timing(self._book, event.state, playhead, self._kind)
        return self._book, []

    def _map_seed(self, event: FeedEvent, now: datetime) -> datetime | None:
        """Return the heartbeat of the state as the seed of the map clock, or None.

        None covers a missing heartbeat, one outside the model years, and one more than MAP_SEED_TOLERANCE_S from `now`.
        With no seed the first stamp sets the clock with no check.
        """
        head = self._heartbeat_head(event)
        return head if head is not None and abs((head - now).total_seconds()) <= MAP_SEED_TOLERANCE_S else None

    def _tick(self, event: FeedEvent) -> ReplayTick:
        # A change always has a time stamp (the client refuses one without it). Convert it before any state changes.
        stamp = None if event.timestamp is None else _utc_stamp(event.timestamp)
        malformed = event.kind == "change" and stamp is None
        # The raise is outside any except block, so the error holds no context (iteration 22, criterion 30).
        if malformed:
            raise FeedProtocolError(BAD_TIMESTAMP)
        now = self._now()
        self._last_change_at = now
        events: list[ReplayEvent]
        if event.kind == "snapshot":
            self._note_connection(event)
            self._snapshot_at = self._options.monotonic()
            playhead = self._heartbeat_head(event) or now
            events = snapshot_events(event.state, now)
            key = session_key_of(event.state)
            same_session = key is not None and key == self._session_key
            self._book = book_from_state(event.state, self._book if same_session else None)
            self._timing_hold = None
            self._map = LiveMap.open(event.state, self._options.tracks, self._map_seed(event, now))
            switched = self._note_session_key(event, now, now)
        else:
            playhead = stamp or now
            switched = self._note_session_key(event, now, playhead)
            self._book, events = self._change(event, playhead)
            self._map.observe(event, playhead)
        self._refresh_people(event, switched)
        self.data_head = playhead
        tick = ReplayTick(self._index, playhead, tuple(events))
        self._index += 1
        return tick

    def _is_healthy(self) -> bool:
        """Return True when the connection gave its snapshot and has run `healthy_after_s` since then."""
        started = self._snapshot_at
        return started is not None and self._options.monotonic() - started >= self._options.restart.healthy_after_s

    async def _restart_after(self, exc: FeedProtocolError) -> bool:
        """Wait and prepare a restart, and return True. Return False and set `stop` when a restart bound is met."""
        policy = self._options.restart
        if self._is_healthy():
            self._in_a_row = 0
        if self._in_a_row >= policy.max_in_a_row or self.restarts >= policy.max_total:
            self.stop = notice_for(exc)
            return False
        self._in_a_row += 1
        self.restarts += 1
        self.generation += 1
        # A new updates() call numbers its connections from 1 again, and the snapshot of it starts no new generation.
        self._connection = 0
        self._snapshot_at = None
        self.restart_notices.append(RESTARTING.format(n=self._in_a_row, m=policy.max_in_a_row))
        await self._options.sleep(policy.wait_s(self._in_a_row))
        return True

    async def _read(self, client: FeedClient) -> AsyncGenerator[ReplayTick]:
        """Yield the ticks of one `updates()` call of the client. A fatal error ends it with the fixed text in `stop`."""
        try:
            async with contextlib.aclosing(client.updates()) as events:
                async for event in events:
                    yield self._tick(event)
        except (FeedRefusedError, FeedTooLargeError, FeedDroppedError) as exc:
            self.stop = notice_for(exc)

    async def ticks(self) -> AsyncGenerator[ReplayTick]:
        """Yield one tick for each feed event, with `index` 0, 1, 2 and so on.

        A FeedProtocolError restarts the feed within the bounds of RestartPolicy. A refusal, a size error and a
        dropped connection end the iterator at once, with the fixed text in `stop`. Any other exception passes through.
        Bound: the loop makes at most max_total + 1 passes, and each pass but the last follows a counted restart.
        """
        options = self._options
        # FeedClient keeps the cookies of each connection itself, so a bad cookie ends with its connection.
        async with httpx.AsyncClient(transport=options.transport, cookies=no_cookies()) as http:
            client = FeedClient(http, policy=options.policy, sleep=options.sleep, clock=options.monotonic)
            for _ in range(options.restart.max_total + 1):
                try:
                    async with contextlib.aclosing(self._read(client)) as ticks:
                        async for tick in ticks:
                            yield tick
                except FeedProtocolError as exc:
                    if not await self._restart_after(exc):
                        return
                    continue
                return
