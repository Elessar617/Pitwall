"""Shared fakes for the feed-source and live-feed screen tests. No test here opens a socket or reads data/."""

import asyncio
import contextlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from f1feed_fakes import GUARD_S, Conn, FakeClock, FakeFeed, ManualSleep, sse

from pitwall.f1feed import DEFAULT_TOPICS, FeedError, FeedPolicy, FeedState
from pitwall.f1feed.merge import start_state
from pitwall.feedsource.source import FeedOptions, FeedSource, RestartPolicy
from pitwall.models import Circuit, Race
from pitwall.openf1.replay import ReplayTick

FIXTURE = Path(__file__).parent / "fixtures" / "f1feed" / "practice-2-trimmed.txt"


def fixture_records() -> list[dict[str, Any]]:
    """Return the records of the Practice 2 fixture, one for each line."""
    return [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines()]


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


def make_rig(*connections: Conn, restart: RestartPolicy | None = None, **policy: Any) -> Rig:
    """Build a source. `policy` goes to FeedPolicy. No request leaves the process."""
    fake = FakeFeed(*connections)
    transport = RecordingTransport(fake.transport())
    sleep, clock, now = ManualSleep(), FakeClock(), FakeNow(NOW0)
    options = FeedOptions(
        transport=transport,
        sleep=sleep,
        monotonic=clock,
        policy=FeedPolicy(**policy),
        restart=restart or RestartPolicy(),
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
