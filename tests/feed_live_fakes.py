"""Shared fakes for the feed-source and live-feed screen tests. No test here opens a socket or reads data/."""

import asyncio
import contextlib
import copy
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from f1feed_fakes import GUARD_S, Conn, FakeClock, FakeFeed, ManualSleep, change_record, sse
from live_screen_fakes import wait_until
from textual.widgets import DataTable, Static

from pitwall.app import PitwallApp
from pitwall.cache.store import Source, StoreResult
from pitwall.config import AppConfig
from pitwall.errors import JolpicaNetworkError
from pitwall.f1feed import DEFAULT_TOPICS, FeedError, FeedPolicy, FeedState
from pitwall.f1feed.merge import apply_change, start_state
from pitwall.feedsource.source import FeedOptions, FeedSource, RestartPolicy
from pitwall.models import Circuit, Race
from pitwall.openf1.replay import ReplayTick
from pitwall.screens.feed_live import FeedLiveScreen
from pitwall.trackmodel import load_shipped

FIXTURE = Path(__file__).parent / "fixtures" / "f1feed" / "practice-2-trimmed.txt"
SWITCH_FIXTURE = Path(__file__).parent / "fixtures" / "f1feed" / "qualifying-switch-trimmed.txt"


def fixture_records() -> list[dict[str, Any]]:
    """Return the records of the Practice 2 fixture, one for each line."""
    return [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines()]


def switch_records() -> list[dict[str, Any]]:
    """Return the records of the Qualifying switch fixture, one for each line. Record 1 is the handshake answer."""
    return [json.loads(line) for line in SWITCH_FIXTURE.read_text(encoding="utf-8").splitlines()]


def switch_script(*tail: Any) -> list[Any]:
    """Return the switch fixture as a fake-server script: one data line for each record, then the tail items."""
    return [sse(record) for record in switch_records()] + list(tail)


def snapshot_after(records: list[dict[str, Any]], count: int) -> dict[str, Any]:
    """Return a type 3 record that holds the state after the first `count` records of a fixture.

    Record 2 is the snapshot, and each later record is a change. The result is a deep copy, so a test may edit it.
    """
    state = start_state(records[1]["result"], DEFAULT_TOPICS)
    for record in records[2:count]:
        topic, change, _ = record["arguments"]
        state = apply_change(state, topic, change)
    return {"type": 3, "invocationId": "0", "result": copy.deepcopy(dict(state.topics))}


def fixture_snapshot_state() -> FeedState:
    """Return the state that the snapshot of the fixture gives (record 2), before any change."""
    return start_state(fixture_records()[1]["result"], DEFAULT_TOPICS)


def state_of(**topics: Any) -> FeedState:
    """Return a state that holds the given topics, all subscribed."""
    return FeedState(topics=topics, subscribed=frozenset(topics))


def _driver(number: str, tla: str, name: str, team: str, colour: str) -> dict[str, Any]:
    return {"RacingNumber": number, "Tla": tla, "FullName": name, "TeamName": team, "TeamColour": colour}


def _line(position: str, laps: int, pits: int, last: str, gap: str, interval: str) -> dict[str, Any]:
    return {
        "Position": position,
        "NumberOfLaps": laps,
        "NumberOfPitStops": pits,
        "LastLapTime": {"Value": last},
        "GapToLeader": gap,
        "IntervalToPositionAhead": {"Value": interval},
    }


def race_state() -> FeedState:
    """Return a hand-made race state: 3 drivers, a lapped car, and the race field names of FastF1."""
    return state_of(
        SessionInfo={"Type": "Race", "Name": "Race", "Meeting": {"Circuit": {"ShortName": "Yas Marina Circuit"}}},
        DriverList={
            "1": _driver("1", "NOR", "Lando NORRIS", "McLaren", "F47600"),
            "3": _driver("3", "VER", "Max VERSTAPPEN", "Red Bull Racing", "4781D7"),
            "63": _driver("63", "RUS", "George RUSSELL", "Mercedes", "00D7B6"),
        },
        TimingData={
            "Lines": {
                "1": _line("1", 12, 1, "1:31.250", "", ""),
                "3": _line("2", 12, 1, "1:31.900", "+3.500", "+3.500"),
                "63": _line("3", 11, 2, "1:33.000", "1 LAP", "+12.100"),
            }
        },
        TimingAppData={
            "Lines": {
                "1": {"Stints": [{"Compound": "MEDIUM", "TotalLaps": 8, "StartLaps": 0}]},
                "3": {"Stints": [{"Compound": "HARD", "TotalLaps": 12, "StartLaps": 0}]},
                "63": {"Stints": [{"Compound": "SOFT", "TotalLaps": 11, "StartLaps": 0}]},
            }
        },
        RaceControlMessages={
            "Messages": [{"Utc": "2026-12-06T13:05:10", "Category": "Flag", "Flag": "GREEN", "Message": "GREEN FLAG"}]
        },
    )


def make_race(
    *, start: datetime, race_name: str = "Abu Dhabi Grand Prix", sessions: dict[str, datetime] | None = None
) -> Race:
    """Return a Race that starts at `start`. `sessions` names the other session times (fp1, qualifying and so on)."""
    circuit = Circuit("yas_marina", "", "Yas Marina Circuit", 24.47, 54.6, "Abu Dhabi", "UAE")
    times = {"fp1": None, "fp2": None, "fp3": None, "qualifying": None, "sprint": None, "sprint_qualifying": None}
    times.update(sessions or {})
    return Race(
        2026,
        24,
        "",
        race_name,
        circuit,
        start,
        fp1=times["fp1"],
        fp2=times["fp2"],
        fp3=times["fp3"],
        qualifying=times["qualifying"],
        sprint=times["sprint"],
        sprint_qualifying=times["sprint_qualifying"],
    )


def fixture_script(*tail: Any) -> list[Any]:
    """Return the fixture as a fake-server script: one data line for each record, then the tail items."""
    return [sse(record) for record in fixture_records()] + list(tail)


def timing_records() -> list[dict[str, Any]]:
    """Return the 200 TimingData change records of the fixture, in feed order."""
    return [r for r in fixture_records()[2:] if r.get("type") == 1 and r["arguments"][0] == "TimingData"]


def edited_snapshot_script(edit: Callable[[dict[str, Any]], None], *tail: Any) -> list[Any]:
    """Return the handshake answer and the snapshot of the fixture with `edit` applied to its result, then the tail."""
    records = copy.deepcopy(fixture_records())
    edit(records[1]["result"])
    return [sse(records[0]), sse(records[1]), *tail]


def circuit_key_edit(key: int) -> Callable[[dict[str, Any]], None]:
    """Return an edit of a snapshot result that sets the circuit key."""

    def edit(result: dict[str, Any]) -> None:
        result["SessionInfo"]["Meeting"]["Circuit"]["Key"] = key

    return edit


def short_layout_edit(result: dict[str, Any]) -> None:
    """Edit a snapshot result so that every driver lists 5, 9 and 9 mini-sectors."""
    for body in result["TimingData"]["Lines"].values():
        body["Sectors"][2]["Segments"].pop()


def timing_only_script(*tail: Any) -> list[Any]:
    """Return the handshake answer, the snapshot and the 200 TimingData changes of the fixture, then the tail items.

    The full fixture ends 26 minutes after its last crossing, so every marker is stale at its end. This script ends
    at the last TimingData change, where 19 drivers have a marker.
    """
    return [sse(record) for record in [*fixture_records()[:2], *timing_records()]] + list(tail)


def heartbeat_after(seconds: float) -> bytes:
    """Return a Heartbeat change, stamped `seconds` after the last TimingData change of the fixture."""
    moment = datetime.fromisoformat(timing_records()[-1]["arguments"][2]) + timedelta(seconds=seconds)
    stamp = moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return sse(change_record("Heartbeat", {"Utc": stamp}, stamp))


class FakeNow:
    """The injected wall clock of a source or a screen. It moves only when the test moves it."""

    def __init__(self, start: datetime) -> None:
        self.value = start

    def __call__(self) -> datetime:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += timedelta(seconds=seconds)


class RecordingTransport(httpx.AsyncBaseTransport):
    """A transport that wraps another one and counts its close."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self.inner = inner
        self.closed = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self.inner.handle_async_request(request)

    async def aclose(self) -> None:
        self.closed += 1
        await self.inner.aclose()


NOW0 = datetime(2026, 12, 4, 13, 50, tzinfo=UTC)


@dataclass
class Rig:
    """A FeedSource on a fake server, with the manual sleep, the fake clocks and a recording transport."""

    fake: FakeFeed
    source: FeedSource
    sleep: ManualSleep
    clock: FakeClock
    now: FakeNow
    transport: RecordingTransport


def make_rig(
    *connections: Conn, restart: RestartPolicy | None = None, tracks: Callable[[int], Any] | None = None, **policy: Any
) -> Rig:
    """Build a source. `policy` goes to FeedPolicy, and `tracks` is the track loader. No request leaves the process."""
    fake = FakeFeed(*connections)
    transport = RecordingTransport(fake.transport())
    sleep, clock, now = ManualSleep(), FakeClock(), FakeNow(NOW0)
    options = FeedOptions(
        transport=transport,
        sleep=sleep,
        monotonic=clock,
        policy=FeedPolicy(**policy),
        restart=restart or RestartPolicy(),
        tracks=load_shipped if tracks is None else tracks,
    )
    return Rig(fake, FeedSource(options, now=now), sleep, clock, now, transport)


async def take(source: FeedSource, count: int) -> list[ReplayTick]:
    """Read `count` ticks, then close the iterator. The guard fails a hung test and decides nothing."""
    got: list[ReplayTick] = []
    async with asyncio.timeout(GUARD_S), contextlib.aclosing(source.ticks()) as ticks:
        async for tick in ticks:
            got.append(tick)
            if len(got) == count:
                break
    return got


async def drain(source: FeedSource) -> tuple[list[ReplayTick], FeedError | None]:
    """Read ticks until the iterator ends. Return them with the feed error that escaped, or None."""
    got: list[ReplayTick] = []
    try:
        async with asyncio.timeout(GUARD_S), contextlib.aclosing(source.ticks()) as ticks:
            async for tick in ticks:
                got.append(tick)
    except FeedError as error:
        return got, error
    return got, None


class TickPump:
    """Run `source.ticks()` in a task, so that the source goes on while the test waits on a sleep or a gate."""

    def __init__(self, source: FeedSource) -> None:
        self.queue: asyncio.Queue[ReplayTick] = asyncio.Queue()
        self._ended = asyncio.Event()
        self.task = asyncio.create_task(self._run(source))

    async def _run(self, source: FeedSource) -> None:
        try:
            async with contextlib.aclosing(source.ticks()) as ticks:
                async for tick in ticks:
                    self.queue.put_nowait(tick)
        finally:
            self._ended.set()

    async def next(self) -> ReplayTick:
        """Return the next tick. The guard fails a hung test and decides nothing."""
        async with asyncio.timeout(GUARD_S):
            return await self.queue.get()

    async def finished(self) -> None:
        """Wait until `ticks()` ends, and raise the exception that ended it."""
        async with asyncio.timeout(GUARD_S):
            await self._ended.wait()
        self.task.result()

    async def stop(self) -> None:
        """Cancel the task and wait for it. A task that ended with an error raises that error here."""
        self.task.cancel()
        await asyncio.wait({self.task})
        if not self.task.cancelled():
            self.task.result()


@dataclass
class ScreenRig:
    """A PitwallApp with the feed screen on a fake server. `source` seams are the same as in Rig."""

    app: PitwallApp
    fake: FakeFeed
    sleep: ManualSleep
    clock: FakeClock
    now: FakeNow
    transport: RecordingTransport
    store: "FakeStore"


class FakeStore:
    """A store with the three read methods that the app and the screen call. It serves a fixed schedule."""

    def __init__(self, races: list[Race], *, fail_schedule_from_call: int | None = None) -> None:
        self.races = races
        self.schedule_calls = 0
        self._fail_from = fail_schedule_from_call

    def _result(self, data: list[Any]) -> StoreResult:
        return StoreResult(data=data, fetched_at=NOW0, source=Source.CACHE)

    async def get_schedule(self, season: int) -> StoreResult:
        self.schedule_calls += 1
        if self._fail_from is not None and self.schedule_calls >= self._fail_from:
            raise JolpicaNetworkError("[bold]down[/bold]\x1b[2J")
        return self._result(self.races)

    async def get_driver_standings(self, season: int) -> StoreResult:
        return self._result([])

    async def get_constructor_standings(self, season: int) -> StoreResult:
        return self._result([])


def open_races(*, at: datetime = NOW0) -> list[Race]:
    """Return a schedule where the Practice 2 session of `at` is open (it started 50 minutes before)."""
    return [make_race(start=at + timedelta(days=2), sessions={"fp2": at - timedelta(minutes=50)})]


def make_screen_rig(
    *connections: Conn,
    races: list[Race] | None = None,
    store: FakeStore | None = None,
    tracks: Callable[[int], Any] | None = None,
    **policy: Any,
) -> ScreenRig:
    """Build the app with the feed screen as its `live` screen, with `tracks` as the track loader. No request leaves the process."""
    fake = FakeFeed(*connections)
    transport = RecordingTransport(fake.transport())
    sleep, clock, now = ManualSleep(), FakeClock(), FakeNow(NOW0)
    options = FeedOptions(
        transport=transport,
        sleep=sleep,
        monotonic=clock,
        policy=FeedPolicy(**policy),
        tracks=load_shipped if tracks is None else tracks,
    )
    the_store = store or FakeStore(open_races() if races is None else races)
    config = AppConfig(season=2026, live=True, live_source="feed")
    app = PitwallApp(config, store=the_store, now=now, feed_options=options)  # ty: ignore[invalid-argument-type] - FakeStore has the three methods of SeasonStore
    return ScreenRig(app, fake, sleep, clock, now, transport, the_store)


async def open_feed_live(rig: ScreenRig, pilot: Any) -> None:
    """Wait for the season load of the app, then press `l` to show the feed screen."""
    await rig.app.workers.wait_for_complete()
    await pilot.pause()
    await pilot.press("l")
    await pilot.pause()


def head_script(*tail: Any) -> list[Any]:
    """Return the handshake answer and the snapshot of the fixture, then the tail items."""
    return fixture_script()[:2] + list(tail)


def parts_of(rig: ScreenRig) -> tuple[Static, DataTable, Static]:
    """Return the status line, the tower table and the map pane of the screen that shows."""
    screen = rig.app.screen
    return (
        screen.query_one("#live-status", Static),
        screen.query_one("#live-table", DataTable),
        screen.query_one("#live-map", Static),
    )


def cells(table: DataTable, row: int) -> list[str]:
    """Return the plain text of each cell of a tower row."""
    return [cell.plain for cell in table.get_row_at(row)]


async def wait_tower(rig: ScreenRig, pilot: Any, rows: int) -> DataTable:
    """Wait until the tower shows `rows` rows."""
    _, table, _ = parts_of(rig)
    await wait_until(pilot, lambda: table.display and table.row_count == rows, "tower rows")
    return table


async def show_tower(rig: ScreenRig, pilot: Any, rows: int) -> DataTable:
    """Show the feed screen and wait until the tower shows `rows` rows."""
    await open_feed_live(rig, pilot)
    return await wait_tower(rig, pilot, rows)


def feed_screen(rig: ScreenRig) -> FeedLiveScreen:
    """Return the screen that shows, typed as the feed screen. Fail when another screen shows."""
    screen = rig.app.screen
    if not isinstance(screen, FeedLiveScreen):
        raise TypeError(type(screen).__name__)
    return screen
