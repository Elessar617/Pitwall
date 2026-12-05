"""The Live screen across a session switch on one connection (SPEC 25, criteria 21 to 23)."""

import asyncio
from datetime import timedelta
from typing import Any

import derive_session_switch_literals as derive
from conftest import notifications
from f1feed_fakes import Conn, WaitFor, change_record, sse
from feed_live_fakes import (
    NOW0,
    cells,
    fixture_records,
    make_race,
    make_screen_rig,
    parts_of,
    show_tower,
    switch_records,
    timing_records,
)
from live_screen_fakes import wait_until

from pitwall.feedsource import notices

EXPECTED = derive.EXPECTED
GLYPH = "●"
BRAILLE_BASE = "⠀"
LAST_LAP, INTERVAL, GAP = 4, 2, 3


def _qualifying_races() -> list[Any]:
    """A schedule where Qualifying started 50 minutes before NOW0, so the screen follows it."""
    return [make_race(start=NOW0 + timedelta(days=2), sessions={"qualifying": NOW0 - timedelta(minutes=50)})]


def _is_rebuilt(table) -> bool:
    """Return True when the tower shows the positions of the rebuild record and no last lap of any session."""
    rows = [cells(table, row) for row in range(table.row_count)]
    return [row[0] for row in rows] == [str(n) for n in range(1, 23)] and {row[LAST_LAP] for row in rows} == {"\u2014"}


def _plain(widget) -> str:
    content = widget.content
    return getattr(content, "plain", str(content))


async def test_the_status_names_the_session_that_the_feed_reports(monkeypatch):
    records = switch_records()
    rebuild = EXPECTED["TimingData rebuild record"]
    gate = asyncio.Event()
    script = [sse(records[0]), sse(records[1]), WaitFor(gate), *(sse(r) for r in records[2:rebuild])]
    rig = make_screen_rig(Conn(script=[*script, WaitFor(asyncio.Event())]), races=_qualifying_races())
    async with rig.app.run_test(size=(120, 40)) as pilot:
        table = await show_tower(rig, pilot, 22)
        status, _, _ = parts_of(rig)

        before = str(status.content)
        rows_before = [cells(table, row) for row in range(22)]
        gate.set()
        await wait_until(pilot, lambda: _is_rebuilt(table), "rebuilt tower")

        assert before.startswith("Live · data to ") and before.endswith(" · Practice 3")
        assert len(rows_before) == 22
        assert str(status.content).endswith(" · Qualifying")
        assert table.row_count == 22
        assert notifications(rig.app) == []


async def test_the_tower_shows_no_value_of_the_previous_session_after_the_switch():
    records = switch_records()
    rebuild = EXPECTED["TimingData rebuild record"]
    gate = asyncio.Event()
    script = [sse(records[0]), sse(records[1]), WaitFor(gate), *(sse(r) for r in records[2:rebuild])]
    rig = make_screen_rig(Conn(script=[*script, WaitFor(asyncio.Event())]), races=_qualifying_races())
    async with rig.app.run_test(size=(120, 40)) as pilot:
        table = await show_tower(rig, pilot, 22)

        old_laps = {cells(table, row)[LAST_LAP] for row in range(22)}
        gate.set()
        await wait_until(pilot, lambda: _is_rebuilt(table), "rebuilt tower")
        rows = [cells(table, row) for row in range(22)]

        assert old_laps == set(EXPECTED["Practice 3 last lap cells"])
        assert {row[LAST_LAP] for row in rows}.isdisjoint(EXPECTED["Practice 3 last lap cells"])
        assert [(row[0], row[INTERVAL], row[GAP]) for row in rows] == EXPECTED["rebuild cells by position"]


async def test_the_map_pane_survives_the_switch_with_no_old_marker():
    records = fixture_records()
    gate = asyncio.Event()
    stamp = timing_records()[-1]["arguments"][2]
    switch = change_record("SessionInfo", {"Key": 11431}, stamp)
    script = [sse(r) for r in [*records[:2], *timing_records()]] + [
        WaitFor(gate),
        sse(switch),
        WaitFor(asyncio.Event()),
    ]
    rig = make_screen_rig(Conn(script=script))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        _, _, pane = parts_of(rig)
        await wait_until(pilot, lambda: _plain(pane).count(GLYPH) > 0, "markers before the switch")
        before = (_plain(pane).count(GLYPH), pane.border_title)

        gate.set()
        await wait_until(pilot, lambda: _plain(pane).count(GLYPH) == 0, "no marker after the switch")
        outline = sum(1 for char in _plain(pane) if char > BRAILLE_BASE)

        assert before[0] > 0
        assert before[1] == notices.MAP_TITLE_ESTIMATED
        assert pane.border_title == notices.MAP_TITLE_ESTIMATED
        assert outline > 0
        assert pane.display is True
