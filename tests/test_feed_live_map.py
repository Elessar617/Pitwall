"""The estimated map on the feed Live screen (SPEC 24, criteria 25 to 27)."""

import asyncio

from f1feed_fakes import Conn, WaitFor
from feed_live_fakes import head_script, heartbeat_after, make_screen_rig, parts_of, show_tower, timing_only_script
from live_screen_fakes import wait_until
from trackmodel_fakes import golden

from pitwall.feedsource import notices

GLYPH = "●"
BRAILLE_BASE = "⠀"
LAST_TIMING_TIME = "13:45:38"


def _plain(widget) -> str:
    content = widget.content
    return getattr(content, "plain", str(content))


def _glyphs(widget) -> int:
    return _plain(widget).count(GLYPH)


def _braille(widget) -> int:
    return sum(1 for char in _plain(widget) if char > BRAILLE_BASE)


async def _wait_for_status(rig, pilot, text: str) -> None:
    status, _, _ = parts_of(rig)
    await wait_until(pilot, lambda: text in str(status.content), f"status with {text}")


async def test_the_fixture_replay_shows_the_outline_and_19_markers():
    cells = golden()["fixture"]["cells"]
    rig = make_screen_rig(Conn(script=timing_only_script(WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        table = await show_tower(rig, pilot, 22)
        await _wait_for_status(rig, pilot, f"data to {LAST_TIMING_TIME}")
        _, _, map_widget = parts_of(rig)

        lines = _plain(map_widget).split("\n")
        assert map_widget.display is True
        assert map_widget.border_title == notices.MAP_TITLE_ESTIMATED
        assert (len(lines), {len(line) for line in lines}) == (32, {56})
        assert _glyphs(map_widget) == cells["marker_cells"] == 19
        assert _braille(map_widget) == cells["outline_cells_with_markers"] == 151
        assert table.row_count == 22


async def test_the_snapshot_alone_shows_the_outline_and_no_marker():
    cells = golden()["fixture"]["cells"]
    rig = make_screen_rig(Conn(script=head_script(WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        _, _, map_widget = parts_of(rig)

        assert map_widget.border_title == notices.MAP_TITLE_ESTIMATED
        assert _glyphs(map_widget) == 0
        assert _braille(map_widget) == cells["outline_cells"] == 170


async def test_a_car_with_no_estimate_has_no_marker_on_the_map():
    rig = make_screen_rig(Conn(script=timing_only_script(heartbeat_after(121), WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        await _wait_for_status(rig, pilot, "data to 13:47:39")
        _, _, map_widget = parts_of(rig)

        assert _glyphs(map_widget) == 0
        assert _braille(map_widget) == 170


async def test_the_view_key_keeps_the_estimated_title():
    rig = make_screen_rig(Conn(script=timing_only_script(WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        await _wait_for_status(rig, pilot, f"data to {LAST_TIMING_TIME}")
        _, _, map_widget = parts_of(rig)

        await pilot.press("v")
        await pilot.pause()

        assert map_widget.border_title == notices.MAP_TITLE_ESTIMATED


async def test_the_map_pane_is_hidden_at_width_80():
    rig = make_screen_rig(Conn(script=timing_only_script(WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(80, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        await _wait_for_status(rig, pilot, f"data to {LAST_TIMING_TIME}")
        _, _, map_widget = parts_of(rig)

        assert map_widget.display is False
        assert map_widget.border_title == ""


async def test_the_map_returns_when_the_terminal_gets_wide():
    gate = asyncio.Event()
    rig = make_screen_rig(Conn(script=timing_only_script(WaitFor(gate), heartbeat_after(0), WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(80, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        await _wait_for_status(rig, pilot, f"data to {LAST_TIMING_TIME}")
        _, _, map_widget = parts_of(rig)
        assert map_widget.display is False

        await pilot.resize_terminal(120, 40)
        await pilot.pause()
        gate.set()
        await wait_until(pilot, lambda: map_widget.display, "the pane shows")

        assert map_widget.border_title == notices.MAP_TITLE_ESTIMATED
        assert _glyphs(map_widget) == 19
