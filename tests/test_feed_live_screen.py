"""The feed screen: tower, map pane, race rule and text safety (SPEC 23, criteria 22 to 25)."""

import asyncio

import rich.text
from f1feed_fakes import Conn, WaitFor, good_script, snapshot_record, sse
from feed_live_fakes import (
    cells,
    edited_snapshot_script,
    feed_screen,
    head_script,
    make_screen_rig,
    open_feed_live,
    parts_of,
    race_state,
    show_tower,
)
from live_screen_fakes import wait_until

from pitwall.feedsource import notices
from pitwall.screens.feed_live import FeedLiveScreen


async def test_live_key_shows_the_feed_screen_and_the_pinned_tower():
    rig = make_screen_rig(Conn(script=head_script(WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        table = await show_tower(rig, pilot, 22)

        assert isinstance(rig.app.screen, FeedLiveScreen)
        assert table.display is True
        assert [cells(table, row)[1] for row in range(3)] == ["NOR", "VER", "RUS"]
        assert cells(table, 0)[0] == "1"


async def test_tower_cells_for_gap_last_lap_and_tyre():
    rig = make_screen_rig(Conn(script=head_script(WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        table = await show_tower(rig, pilot, 22)

        assert cells(table, 0) == ["1", "NOR", "—", "—", "1:29.510", "S"]
        assert cells(table, 1)[2:4] == ["+0.141", "+0.141"]
        assert cells(table, 2)[3] == "+0.592"
        ham = next(cells(table, row) for row in range(22) if cells(table, row)[1] == "HAM")
        assert (ham[0], ham[5]) == ("8", "S")
        status, _, _ = parts_of(rig)
        assert str(status.content) == "Live · data to 13:45:03 UTC · last change 0 s ago · Practice 2"


async def test_map_pane_shows_the_estimated_outline_at_width_120():
    rig = make_screen_rig(Conn(script=head_script(WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        _, _, map_widget = parts_of(rig)

        assert map_widget.display is True
        assert map_widget.border_title == notices.MAP_TITLE_ESTIMATED
        assert isinstance(map_widget.content, rich.text.Text)
        assert map_widget.content.spans == []
        assert [len(line) for line in map_widget.content.plain.split("\n")] == [56] * 32


async def test_map_pane_is_hidden_at_width_80():
    rig = make_screen_rig(Conn(script=head_script(WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(80, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        _, _, map_widget = parts_of(rig)

        assert map_widget.display is False
        assert map_widget.border_title == ""


def race_script():
    return [sse({}), sse(snapshot_record(dict(race_state().topics))), WaitFor(asyncio.Event())]


async def test_race_tower_shows_interval_and_gap_to_leader():
    rig = make_screen_rig(Conn(script=race_script()))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        table = await show_tower(rig, pilot, 3)

        assert cells(table, 0) == ["1", "NOR", "—", "—", "1:31.250", "M"]
        assert cells(table, 1) == ["2", "VER", "+3.500", "+3.500", "1:31.900", "H"]
        assert cells(table, 2) == ["3", "RUS", "+12.100", "1 LAP", "1:33.000", "S"]


def hostile_race_topics():
    topics = dict(race_state().topics)
    drivers = dict(topics["DriverList"])
    drivers["1"] = {**drivers["1"], "Tla": "[bold red]X[/]"}
    topics["DriverList"] = drivers
    lines = dict(topics["TimingData"]["Lines"])
    lines["3"] = {**lines["3"], "GapToLeader": "+1\x1b[2J L"}
    topics["TimingData"] = {"Lines": lines}
    topics["RaceControlMessages"] = {"Messages": [{"Utc": "2026-12-06T13:05:10", "Message": "[red]STOP[/red]\x1b"}]}
    return topics


async def test_markup_and_control_characters_in_feed_text_render_as_plain_text():
    script = [sse({}), sse(snapshot_record(hostile_race_topics())), WaitFor(asyncio.Event())]
    rig = make_screen_rig(Conn(script=script))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        table = await show_tower(rig, pilot, 3)
        status, _, map_widget = parts_of(rig)

        assert cells(table, 0)[1] == "[bold red]X[/]"
        assert cells(table, 1)[3] == "+1[2J L"
        for cell in table.get_row_at(0) + table.get_row_at(1):
            assert isinstance(cell, rich.text.Text)
        assert table.get_row_at(0)[1].spans == []
        assert isinstance(status.content, rich.text.Text)
        assert status.content.spans == []
        assert isinstance(map_widget.content, rich.text.Text)
        assert map_widget.content.spans == []


async def test_the_table_stays_hidden_until_the_feed_lists_drivers():
    rig = make_screen_rig(Conn(script=good_script(WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await open_feed_live(rig, pilot)
        status, table, map_widget = parts_of(rig)
        await wait_until(pilot, lambda: str(status.content).startswith("Live · "), "data status")

        assert table.display is False
        assert map_widget.display is False
        assert table.row_count == 0


LONG_NAME = "N" * 64


def long_name_edit(result):
    result["SessionInfo"]["Name"] = LONG_NAME


async def test_the_fresh_status_line_is_one_row_at_width_80():
    rig = make_screen_rig(Conn(script=edited_snapshot_script(long_name_edit, WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(80, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        status, _, _ = parts_of(rig)

        assert status.region.height == 1
        assert str(status.content).startswith("Live · data to 13:45:03 UTC · last change 0 s ago · NNN")


async def test_a_stale_status_line_under_an_hour_is_one_row_at_width_100():
    rig = make_screen_rig(Conn(script=edited_snapshot_script(long_name_edit, WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(100, 40)) as pilot:
        await show_tower(rig, pilot, 22)

        rig.now.advance(3_000)
        feed_screen(rig)._refresh_age()
        await pilot.pause()
        status, _, _ = parts_of(rig)

        assert status.region.height == 1
        assert str(status.content).endswith("\u2026 · stale")


BREAK_NAMES = ["Practice\n2", "X\r\nY", "A\tB\tC\tD"]
WIDE_NAMES = [
    "\u2764\ufe0f" * 24,
    "\u263a\ufe0f" * 24,
    "\u2714\ufe0f" * 24,
    "#\ufe0f" * 24,
    "\u2630" * 24,
    "\u4dc0" * 23,
    "\U0001f468\u200d\U0001f469\u200d\U0001f467" * 9,
    "\u00e9" * 40,
]
ROW_NAMES = [LONG_NAME, *BREAK_NAMES, *WIDE_NAMES]


async def _status_rows(name, width, ages):
    """Show the feed with the session `name`, move the fake clock to each age, and return the rows of the status line."""

    def edit(result):
        result["SessionInfo"]["Name"] = name

    rig = make_screen_rig(Conn(script=edited_snapshot_script(edit, WaitFor(asyncio.Event()))))
    rows = []
    async with rig.app.run_test(size=(width, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        elapsed = 0
        for age in ages:
            rig.now.advance(age - elapsed)
            elapsed = age
            feed_screen(rig)._refresh_age()
            await pilot.pause()
            rows.append(parts_of(rig)[0].region.height)
    return rows


async def test_the_fresh_status_line_is_one_row_at_width_80_at_each_fresh_age():
    assert await _status_rows(LONG_NAME, 80, [0, 59, 60, 119]) == [1, 1, 1, 1]
    for name in ROW_NAMES[1:]:
        assert await _status_rows(name, 80, [119]) == [1], name


async def test_a_stale_status_line_under_an_hour_is_one_row_at_width_100_for_each_name():
    for name in ROW_NAMES:
        assert await _status_rows(name, 100, [3_599]) == [1], name
