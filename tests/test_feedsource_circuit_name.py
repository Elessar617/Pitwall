"""FeedSource holds the circuit name that the feed gives, and it never keeps the name of an old circuit."""

import asyncio
import contextlib
from typing import Any

import derive_session_switch_literals as derive
import pytest
from f1feed_fakes import GUARD_S, Conn, Drop, WaitFor, change_record, sse
from feed_live_fakes import (
    TickPump,
    edited_snapshot_script,
    head_script,
    make_rig,
    switch_script,
    take,
    timing_only_script,
)

from pitwall.feedsource.source import FeedSource

YAS = "Yas Marina Circuit"
STAMP = "2026-12-04T13:46:00Z"
# A SessionInfo change that says nothing about the circuit.
OTHER_DATA = {"ArchiveStatus": {"Status": "Generating"}}


def _circuit(**fields: Any) -> dict[str, Any]:
    """Return a SessionInfo change that holds the given fields of the circuit. The snapshot has the circuit key 70."""
    return {"Meeting": {"Circuit": fields}}


async def _names_after(*changes: dict[str, Any]) -> list[str | None]:
    """Return the circuit name of the source after the snapshot of Yas Marina and after each SessionInfo change."""
    stamped = [sse(change_record("SessionInfo", change, STAMP)) for change in changes]
    source = make_rig(Conn(script=head_script(*stamped, WaitFor(asyncio.Event())))).source
    names: list[str | None] = []
    async with asyncio.timeout(GUARD_S), contextlib.aclosing(source.ticks()) as ticks:
        async for _tick in ticks:
            names.append(source.circuit_name)
            if len(names) == 1 + len(changes):
                break
    return names


def test_a_new_source_has_no_circuit_name():
    assert FeedSource().circuit_name is None


async def test_a_snapshot_gives_the_circuit_name():
    assert await _names_after() == [YAS]


# The changes after the snapshot, and the name after each of them.
KEPT_OR_REPLACED = {
    "a change with no circuit keeps the name": ([OTHER_DATA], [YAS]),
    "the same circuit key keeps the name": ([_circuit(Key=70)], [YAS]),
    "a name alone replaces the name": ([_circuit(ShortName="Monza")], ["Monza"]),
    "a new circuit gives its name": ([_circuit(Key=39, ShortName="Monza")], ["Monza"]),
    "the name of a new circuit stays": ([_circuit(Key=39, ShortName="Monza"), OTHER_DATA], ["Monza", "Monza"]),
    "a new session gives its name": ([{"Key": 11999, **_circuit(Key=39, ShortName="Monza")}], ["Monza"]),
    "the name of a new session stays": (
        [{"Key": 11999, **_circuit(Key=39, ShortName="Monza")}, OTHER_DATA],
        ["Monza", "Monza"],
    ),
}


@pytest.mark.parametrize(("changes", "names"), KEPT_OR_REPLACED.values(), ids=KEPT_OR_REPLACED.keys())
async def test_the_circuit_name_follows_the_feed(changes, names):
    assert await _names_after(*changes) == [YAS, *names]


# The merged state still holds the name of Yas Marina in most of these cases, so the source must not read it back.
CLEARED = {
    "a new circuit key with no name": ([_circuit(Key=71)], [None]),
    "other data after a new circuit key": ([_circuit(Key=71), OTHER_DATA], [None, None]),
    "the old circuit key again": ([_circuit(Key=71), _circuit(Key=70)], [None, None]),
    "a name after a new circuit key": ([_circuit(Key=39), _circuit(ShortName="Monza")], [None, "Monza"]),
    "a new session with no circuit": ([{"Key": 11999}], [None]),
    "a new session with the same circuit key": ([{"Key": 11999, **_circuit(Key=70)}], [None]),
    "other data after a new session": ([{"Key": 11999}, OTHER_DATA, _circuit(Key=70)], [None, None, None]),
    "a name after a new session": ([{"Key": 11999}, _circuit(ShortName="Monza")], [None, "Monza"]),
    "a deleted name": ([_circuit(_deleted=["ShortName"])], [None]),
    "a null circuit": ([{"Meeting": {"Circuit": None}}], [None]),
    "a null meeting": ([{"Meeting": None}], [None]),
    "a key frame with no meeting": ([{"Key": 11430, "_kf": True}], [None]),
    "a null name": ([_circuit(ShortName=None)], [None]),
    "a number as the name": ([_circuit(ShortName=7)], [None]),
    "an object as the name": ([_circuit(ShortName={"a": "Monza"})], [None]),
}


@pytest.mark.parametrize(("changes", "names"), CLEARED.values(), ids=CLEARED.keys())
async def test_the_name_of_an_old_circuit_does_not_stay(changes, names):
    assert await _names_after(*changes) == [YAS, *names]


async def test_a_change_of_another_topic_keeps_the_circuit_name():
    rig = make_rig(Conn(script=timing_only_script(WaitFor(asyncio.Event()))))

    await take(rig.source, 201)

    assert rig.source.circuit_name == YAS


async def test_the_session_switch_of_the_fixture_gives_the_circuit_name():
    rig = make_rig(Conn(script=switch_script(WaitFor(asyncio.Event()))))

    await take(rig.source, derive.EXPECTED["fixture lines"] - 1)

    assert rig.source.session_name == "Qualifying"
    assert rig.source.circuit_name == YAS


async def test_a_new_snapshot_gives_the_circuit_name_again():
    unnamed = sse(change_record("SessionInfo", _circuit(Key=71), STAMP))
    first = Conn(script=head_script(unnamed, Drop()))
    second = Conn(conn_id="id-2", script=head_script(WaitFor(asyncio.Event())))
    rig = make_rig(first, second)
    pump = TickPump(rig.source)

    await pump.next()
    await pump.next()
    wait = await rig.sleep.arrived(2.0)
    before = rig.source.circuit_name
    wait.release()
    await pump.next()

    assert before is None
    assert rig.source.circuit_name == YAS
    await pump.stop()


# The clean-up and the limit are the ones of the session name.
RAW_NAMES = {
    "white space": ("  Yas\r\n Marina\t Circuit ", YAS),
    "a terminal command": ("Yas\x1b[31m Marina", "Yas[31m Marina"),
    "format characters": ("Yas\u200d Mar\u202e\u00adina", "Yas Marina"),
    "too long": ("N" * 65, "N" * 64),
    "at the limit": ("N" * 64, "N" * 64),
    "empty": ("", None),
    "white space only": (" \n\t ", None),
    "null": (None, None),
    "a number": (7, None),
    "a bool": (True, None),
    "a list": (["Monza"], None),
}


@pytest.mark.parametrize(("raw", "name"), RAW_NAMES.values(), ids=RAW_NAMES.keys())
async def test_the_circuit_name_is_one_clean_line_with_a_limit(raw, name):
    def edit(result: dict[str, Any]) -> None:
        result["SessionInfo"]["Meeting"]["Circuit"]["ShortName"] = raw

    rig = make_rig(Conn(script=edited_snapshot_script(edit, WaitFor(asyncio.Event()))))

    await take(rig.source, 1)

    assert rig.source.circuit_name == name
