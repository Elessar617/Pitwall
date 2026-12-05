"""FeedSource on a session switch of one connection (SPEC 25, criteria 13 to 19)."""

import asyncio
import contextlib
import copy
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import derive_session_switch_literals as derive
import pytest
from f1feed_fakes import GUARD_S, Conn, WaitFor, change_record, sse
from feed_live_fakes import (
    TickPump,
    fixture_records,
    make_rig,
    snapshot_after,
    switch_records,
    switch_script,
    take,
    timing_records,
)

from pitwall.feedsource import notices
from pitwall.feedsource.source import FeedSource
from pitwall.openf1.replay import ReplayTick
from pitwall.trackmodel import load_shipped

EXPECTED = derive.EXPECTED
TICKS = EXPECTED["fixture lines"] - 1
SWITCH_TICK = EXPECTED["switch SessionInfo record"] - 2
STAMP = "2026-12-05T13:47:47.61Z"


def _probe(source: FeedSource) -> tuple[int, int, str | None]:
    return source.generation, source.restarts, source.notice


async def _observe(
    source: FeedSource, count: int, probe: Callable[[FeedSource], Any] = _probe
) -> list[tuple[ReplayTick, Any]]:
    """Read `count` ticks. Record `probe(source)` at the moment that each tick is yielded."""
    seen = []
    async with asyncio.timeout(GUARD_S), contextlib.aclosing(source.ticks()) as ticks:
        async for tick in ticks:
            seen.append((tick, probe(source)))
            if len(seen) == count:
                break
    return seen


def _pits(ticks: list[ReplayTick]) -> dict[int, int]:
    found: dict[int, int] = {}
    for tick in ticks:
        for event in tick.events:
            if event.kind == "pit":
                found[event.payload.driver_number] = found.get(event.payload.driver_number, 0) + 1
    return found


async def test_a_session_info_key_change_raises_the_generation():
    rig = make_rig(Conn(script=switch_script(WaitFor(asyncio.Event()))))

    seen = await _observe(rig.source, TICKS)

    assert [probe for _, probe in seen[:SWITCH_TICK]] == [(0, 0, None)] * SWITCH_TICK
    assert [probe for _, probe in seen[SWITCH_TICK:]] == [(1, 0, None)] * (TICKS - SWITCH_TICK)
    assert rig.source.session_name == "Qualifying"


def _edit_key(key: Any) -> Callable[[list[dict[str, Any]]], list[Any]]:
    """Return a script of the fixture snapshot and one SessionInfo change that holds `key`."""

    def build(records: list[dict[str, Any]]) -> list[Any]:
        return [sse(records[0]), sse(records[1]), sse(change_record("SessionInfo", {"Key": key}, STAMP))]

    return build


def _no_first_key(records: list[dict[str, Any]]) -> list[Any]:
    edited = copy.deepcopy(records)
    del edited[1]["result"]["SessionInfo"]["Key"]
    return [sse(edited[0]), sse(edited[1]), sse(change_record("SessionInfo", {"Key": 11432}, STAMP))]


NO_SWITCH = {
    "the same key (the Started record)": _edit_key(11431),
    "a first key after a snapshot with no key": _no_first_key,
    "a bool": _edit_key(True),
    "a text": _edit_key("11432"),
    "a float": _edit_key(11432.0),
    "a negative number": _edit_key(-1),
    "zero": _edit_key(0),
    "a key over the limit": _edit_key(10**9 + 1),
    "a null": _edit_key(None),
}


@pytest.mark.parametrize("name", list(NO_SWITCH))
async def test_no_switch_for_the_same_key_or_a_bad_key(name):
    rig = make_rig(Conn(script=[*NO_SWITCH[name](switch_records()), WaitFor(asyncio.Event())]))

    seen = await _observe(rig.source, 2)

    assert len(seen) == 2
    assert [probe for _, probe in seen] == [(0, 0, None)] * 2


def _practice_key_change(*changes: dict[str, Any]) -> list[Any]:
    records = fixture_records()
    stamped = [sse(change_record("SessionInfo", change, STAMP)) for change in changes]
    return [sse(records[0]), sse(records[1]), *stamped, WaitFor(asyncio.Event())]


def _names_and_generation(source: FeedSource) -> tuple[str | None, str | None, int]:
    return source.session_name, source.session_type, source.generation


async def test_a_later_session_info_change_keeps_the_cleared_name():
    changes = ({"Key": 11999}, {"ArchiveStatus": {"Status": "Generating"}})
    rig = make_rig(Conn(script=_practice_key_change(*changes)))

    seen = await _observe(rig.source, 3, _names_and_generation)

    assert seen[0][1] == ("Practice 2", "Practice", 0)
    assert seen[1][1] == (None, None, 1)
    assert seen[2][1] == (None, None, 1)


async def test_a_name_after_a_switch_comes_without_the_old_type():
    rig = make_rig(Conn(script=_practice_key_change({"Key": 11999}, {"Name": "Race"})))

    seen = await _observe(rig.source, 3, _names_and_generation)

    assert seen[2][1] == ("Race", None, 1)


async def test_a_key_change_without_a_name_clears_the_session_name():
    rig = make_rig(Conn(script=_practice_key_change({"Key": 11999})))

    seen = await _observe(rig.source, 2, lambda source: (source.session_name, source.session_type))

    assert seen[0][1] == ("Practice 2", "Practice")
    assert seen[1][1] == (None, None)
    assert rig.source.generation == 1


async def test_a_key_change_with_a_name_takes_the_new_name_and_type():
    change = {"Key": 11999, "Name": "Qualifying", "Type": "Qualifying"}
    rig = make_rig(Conn(script=_practice_key_change(change)))

    seen = await _observe(rig.source, 2, lambda source: (source.session_name, source.session_type))

    assert seen[1][1] == ("Qualifying", "Qualifying")


async def test_a_session_switch_resets_the_pit_book_only():
    rig = make_rig(Conn(script=_practice_key_change({"Key": 11999})))

    seen = await _observe(rig.source, 2, lambda source: (len(source._book.rows), len(source._book.messages)))

    assert seen[0][1][0] == 22
    assert seen[0][1][1] > 0
    assert seen[1][1] == (0, seen[0][1][1])


async def test_a_switch_clears_the_restart_notice():
    bad = sse(change_record("WeatherData", {"AirTemp": "20"}, "not a time"))
    records = switch_records()
    gate = asyncio.Event()
    first = Conn(script=[sse(records[0]), sse(records[1]), bad])
    second = Conn(
        conn_id="id-2",
        script=[sse(records[0]), sse(records[1]), WaitFor(gate), sse(records[2]), WaitFor(asyncio.Event())],
    )
    rig = make_rig(first, second)
    pump = TickPump(rig.source)

    await pump.next()
    (await rig.sleep.arrived(2.0)).release()
    await pump.next()
    after_restart = _probe(rig.source)
    gate.set()
    await pump.next()
    after_switch = _probe(rig.source)

    assert after_restart == (1, 1, notices.RESTARTING.format(n=1, m=3))
    assert after_switch == (2, 1, None)
    await pump.stop()


async def test_each_pit_stop_after_the_switch_gives_one_event():
    rig = make_rig(Conn(script=switch_script(WaitFor(asyncio.Event()))))

    ticks = await take(rig.source, TICKS)

    found = _pits(ticks[SWITCH_TICK:])
    assert _pits(ticks[:SWITCH_TICK]) == {}
    assert found == EXPECTED["last pit count of each car"]
    assert sum(found.values()) == EXPECTED["pit count total"]


async def test_race_control_events_after_the_switch_are_of_the_new_session():
    rig = make_rig(Conn(script=switch_script(WaitFor(asyncio.Event()))))

    ticks = await take(rig.source, TICKS)

    old = [(e.ts, e.payload.message) for e in ticks[0].events if e.kind == "race_control"]
    new = [(e.ts, e.payload.message) for t in ticks[SWITCH_TICK:] for e in t.events if e.kind == "race_control"]
    assert len(old) == EXPECTED["snapshot race-control messages"]
    assert new[0][1] == EXPECTED["key frame message"]
    assert len(new) == EXPECTED["race-control messages after the switch"]
    assert set(old).isdisjoint(new)
    assert [e.kind for t in ticks[1:SWITCH_TICK] for e in t.events] == []


async def test_a_snapshot_of_the_new_session_gives_one_event_for_each_stop():
    records = switch_records()
    rebuild = EXPECTED["TimingData rebuild record"]
    snapshot = snapshot_after(records, rebuild)
    pit_changes = [
        record
        for record in records[rebuild:]
        if record["arguments"][0] == "TimingData" and "NumberOfPitStops" in str(record["arguments"][1])
    ]
    script = [sse(records[0]), sse(snapshot), *(sse(r) for r in pit_changes), WaitFor(asyncio.Event())]
    rig = make_rig(Conn(script=script))

    seen = await _observe(rig.source, 1 + len(pit_changes))

    ticks = [tick for tick, _ in seen]
    assert snapshot["result"]["SessionInfo"]["Key"] == EXPECTED["switch SessionInfo key"]
    assert [e for e in ticks[0].events if e.kind == "pit"] == []
    assert {probe for _, probe in seen} == {(0, 0, None)}
    assert _pits(ticks[1:]) == EXPECTED["last pit count of each car"]


class CountingLoader:
    """The shipped track loader, with a list of the keys that it loaded."""

    def __init__(self) -> None:
        self.keys: list[int] = []

    def __call__(self, key: int) -> Any:
        self.keys.append(key)
        return load_shipped(key)


def _stamp_after_the_last_timing_change(seconds: int) -> str:
    moment = datetime.fromisoformat(timing_records()[-1]["arguments"][2]) + timedelta(seconds=seconds)
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@pytest.mark.parametrize(
    ("circuit", "text", "loaded"),
    [(None, None, [70, 70]), (71, notices.MAP_NO_CIRCUIT, [70, 71])],
    ids=["same circuit", "new circuit in the same change"],
)
async def test_a_switch_clears_the_crossings_of_the_old_session(circuit, text, loaded):
    info: dict[str, Any] = {"Key": 11431}
    if circuit is not None:
        info["Meeting"] = {"Circuit": {"Key": circuit}}
    switch = change_record("SessionInfo", info, _stamp_after_the_last_timing_change(1))
    records = fixture_records()
    script = [sse(r) for r in [*records[:2], *timing_records()]] + [sse(switch), WaitFor(asyncio.Event())]
    loader = CountingLoader()
    rig = make_rig(Conn(script=script), tracks=loader)

    def probe(source: FeedSource) -> tuple[int, int, str | None, int]:
        return len(loader.keys), len(source.markers()), source.map_text, source.generation

    seen = await _observe(rig.source, 202, probe)

    assert seen[200][1] == (1, 19, None, 0)
    assert seen[201][1] == (2, 0, text, 1)
    assert loader.keys == loaded
