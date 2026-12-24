"""The map pane of the Live screen is complete in a terminal of each size, or it does not show (live feed and replay).

A narrow terminal shows the tower alone. A low terminal shows a lower map.
"""

import asyncio
import contextlib
import itertools
from pathlib import Path

import pytest
from derive_view_literals import EXPECTED_LOW_MAP_T0
from f1feed_fakes import Conn, Drop, WaitFor
from feed_live_fakes import (
    circuit_key_edit,
    edited_snapshot_script,
    make_screen_rig,
    parts_of,
    show_tower,
    timing_only_script,
)
from live_screen_fakes import SleepGate, caption_row, pane_rows, right_border, wait_until
from textual.app import App
from textual.widgets import DataTable, Static

from pitwall.app import PitwallApp
from pitwall.config import AppConfig
from pitwall.feedsource import notices
from pitwall.openf1 import load_location_all
from pitwall.screens.live_timing import MAP_MIN_SPLIT_WIDTH, MapPane
from pitwall.screens.track_map import MARKER_GLYPH, TrackMap
from pitwall.trackmodel import MapPoint, TrackModel, draw_points, load_shipped

SITE = Path(__file__).resolve().parents[1] / "www"
LIVE_PAGE = SITE / "features" / "live.md"
DEV_LOG = SITE / "dev-log.md"
# The complete right border of the pane: two corners and the 32 rows of the map.
BORDER = "╮" + "│" * 32 + "╯"
CAPTIONS = {"live": "Yas Marina Circuit · 13:45:38 UTC", "replay": "Montreal · 20:30:00 UTC"}
# Each state of the screen in which no tick follows, with the title and the end of the bottom border of its map pane.
QUIET_STATES = {
    "live": (notices.MAP_TITLE_ESTIMATED, " Yas Marina Circuit · 13:45:38 UTC ─╯"),
    "live stopped": (notices.MAP_TITLE_ESTIMATED, "╰" + "─" * 56 + "╯"),
    "replay": ("Track", " Montreal · 20:30:00 UTC ─╯"),
    "replay finished": ("Track", " Montreal · 20:32:30 UTC ─╯"),
}
# The two results of `layout_of`: the tower alone, and the tower with the complete map pane beside it.
ALONE = (False, 80, "")
BESIDE = (True, 48, BORDER)
# The map rows in a terminal of each height. The header, the status line, the two borders of the pane and the footer
# take 5 rows. A map in full size has 32 rows.
MAP_ROWS = {24: 19, 36: 31, 37: 32, 50: 32}
BLANK = "\u2800"


@contextlib.asynccontextmanager
async def live_feed(width, *, height=40, stopped=False):
    """Show the live feed in a terminal of this size, up to its last timing change. No tick follows.

    The feed then waits. When `stopped` is true, the feed ends there, and the server refuses the next connection.
    """
    if stopped:
        rig = make_screen_rig(Conn(script=timing_only_script(Drop())), Conn(negotiate_status=403))
    else:
        rig = make_screen_rig(Conn(script=timing_only_script(WaitFor(asyncio.Event()))))
    last_status = "Live stopped" if stopped else "data to 13:45:38"
    async with rig.app.run_test(size=(width, height)) as pilot:
        await show_tower(rig, pilot, 22)
        status, _, _ = parts_of(rig)
        if stopped:
            (await rig.sleep.arrived(2.0)).release()
        await wait_until(pilot, lambda: last_status in str(status.content), last_status)
        await pilot.pause()
        # The toast with the stop text covers a corner of the pane in a low terminal.
        rig.app.clear_notifications()
        await pilot.pause()
        yield rig.app, pilot


@contextlib.asynccontextmanager
async def replay(width, store, replay_dir, *, height=40, finished=False):
    """Show the first tick of a replay in a terminal of this size, or its end when `finished` is true. No tick follows."""
    gate = SleepGate()
    config = AppConfig(season=2026, replay_dir=str(replay_dir), replay_speed=60.0)
    app = PitwallApp(config=config, store=store, replay_sleep=gate.sleep)
    try:
        async with app.run_test(size=(width, height)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            await pilot.press("l")
            await wait_until(pilot, lambda: len(gate.history) >= 1, "first replay sleep")
            gate.release()
            await wait_until(pilot, lambda: len(gate.history) >= 2, "second replay sleep")
            if finished:
                gate.release(10)
                await app.screen.workers.wait_for_complete()
            await pilot.pause()
            yield app, pilot
    finally:
        gate.release(10)


@pytest.fixture
def show_map(injected_store, excerpt_dir):
    """Return a function that shows the Live screen with a map in a state of QUIET_STATES. A replay is the demo."""
    _conn, _client, store, _requests = injected_store

    def _show(state, width, height=40):
        if state.startswith("live"):
            return live_feed(width, height=height, stopped=state == "live stopped")
        return replay(width, store, excerpt_dir, height=height, finished=state == "replay finished")

    return _show


def panes(app):
    return app.screen.query_one("#live-table", DataTable), app.screen.query_one("#live-map", Static)


def layout_of(app) -> tuple[bool, int, str]:
    """Return whether the map pane shows, the width of the tower, and the right border of the pane on the terminal."""
    table, pane = panes(app)
    return pane.display, table.region.width, right_border(app, pane) if pane.display else ""


def map_pane_rows(app) -> list[str]:
    _, pane = panes(app)
    return pane_rows(app, pane)


@pytest.fixture
def circuits(excerpt_dir):
    """Return the circuit of the live feed and the circuit of the demo."""
    yas_marina = load_shipped(70)
    assert isinstance(yas_marina, TrackModel)
    return {"live": TrackMap(draw_points(yas_marina)), "replay": TrackMap(load_location_all(excerpt_dir))}


def complete_map_rows(rows, circuit: TrackMap) -> int:
    """Return the number of map rows in the rows of the pane. A pane or a circuit that is cut gives 0.

    Each cell of a complete map holds a car, or it equals the same cell of the circuit in this number of rows.
    """
    top, *lines, bottom = rows
    corners = top[0] + top[-1] + bottom[0] + bottom[-1]
    shown = "".join(line[1:-1] for line in lines)
    outline = circuit.draw(len(lines), {}, {}).plain.replace("\n", "")
    complete = all(cell in (place, MARKER_GLYPH) for cell, place in zip(shown, outline, strict=True))
    return len(lines) if corners == "╭╮╰╯" and complete else 0


async def resize(app, pilot, width, height=40) -> None:
    """Give the terminal a new size, and wait until the screen has a layout of this size.

    `region` comes from the last layout. `size` is the size of the terminal, so it is new before the layout.
    """
    await pilot.resize_terminal(width, height)
    await wait_until(pilot, lambda: app.screen.region.size == (width, height), f"a layout of {width}x{height} cells")
    await pilot.pause()


async def open_key_panel(app, pilot) -> None:
    """Open the Keys panel of Textual, as the command palette does. It takes a third of the columns of the screen."""
    row = app.screen.query_one("#live-body")
    app.action_show_help_panel()
    await wait_until(pilot, lambda: row.region.width < app.screen.region.width, "the Keys panel")
    await pilot.pause()


def record_cuts(app) -> list[bool]:
    """Return a list that gets one value for each layout that Textual draws from now on: is the map pane cut?

    Textual gives its signal right after it draws a layout, so a pane that is cut for some milliseconds counts too.
    """
    cuts: list[bool] = []
    _, pane = panes(app)
    row = app.screen.query_one("#live-body")
    app.screen.screen_layout_refresh_signal.subscribe(
        app.screen, lambda _: cuts.append(pane.display and pane.region.right > row.region.right), immediate=True
    )
    return cuts


def record_map_panes(app) -> list[list[str]]:
    """Return a list that gets the rows of the map pane for each layout that Textual draws from now on.

    `record_cuts` tells why a wrong map that shows for some milliseconds counts too.
    """
    drawn: list[list[str]] = []
    app.screen.screen_layout_refresh_signal.subscribe(
        app.screen, lambda _: drawn.append(map_pane_rows(app)), immediate=True
    )
    return drawn


@pytest.mark.parametrize("mode", CAPTIONS)
async def test_the_tower_stands_alone_at_105_columns(show_map, mode):
    async with show_map(mode, 105) as (app, _pilot):
        assert layout_of(app) == ALONE


@pytest.mark.parametrize(("mode", "caption"), CAPTIONS.items())
async def test_the_map_pane_is_complete_at_106_columns(show_map, mode, caption):
    async with show_map(mode, 106) as (app, _pilot):
        _, pane = panes(app)

        assert layout_of(app) == BESIDE
        assert caption_row(app, pane).endswith(f" {caption} ─╯")


async def test_the_limit_is_the_sum_of_the_two_widths_in_the_style_sheet(show_map):
    # The limit does not decide here: 200 columns are enough for each width that a later change can give.
    async with show_map("live", 200) as (app, _pilot):
        widths = [pane.styles.width.cells for pane in panes(app)]

    assert sum(widths) == MAP_MIN_SPLIT_WIDTH


def test_the_live_page_names_the_smallest_width_that_shows_the_map():
    page = " ".join(LIVE_PAGE.read_text(encoding="utf-8").split())

    assert f"it needs a terminal of at least {MAP_MIN_SPLIT_WIDTH} columns" in page
    assert "In a narrower terminal, the timing tower stands alone." in page
    assert "grows to fill" not in page


def test_the_dev_log_names_the_old_width_as_history_and_the_width_of_now():
    blocks = [" ".join(block.split()) for block in DEV_LOG.read_text(encoding="utf-8").split("\n\n")]
    (block,) = [block for block in blocks if "columns wide" in block]

    assert "the map appeared once the terminal was at least 100 columns wide" in block
    assert f"This changed in v0.5.0: the map now needs a terminal of at least {MAP_MIN_SPLIT_WIDTH} columns" in block


@pytest.fixture
def early_ticks(injected_store, excerpt_dir, monkeypatch):
    """Return a replay app, and a list that gets one entry at the first tick of each visit to the Live screen.

    An entry holds the width of the row, and the caption of the map or None. A busy computer can give the first tick
    before the row tells the screen that it has a new size. Here, this order is certain: the screen reads the recording
    at once, and the wait before the first tick takes no time.
    """

    async def at_once(function, *args):
        return function(*args)

    ticks = []
    waits = itertools.count(1)

    async def sleep(_seconds):
        # A visit has two waits: one before its first tick, and one after it, which lasts until the worker ends.
        if next(waits) % 2:
            return
        _, pane = panes(app)
        row = app.screen.query_one("#live-body")
        ticks.append((row.size.width, str(pane.border_subtitle) if pane.display else None))
        await asyncio.Event().wait()

    monkeypatch.setattr(asyncio, "to_thread", at_once)
    _conn, _client, store, _requests = injected_store
    app = PitwallApp(config=AppConfig(season=2026, replay_dir=str(excerpt_dir)), store=store, replay_sleep=sleep)
    return app, ticks


@pytest.mark.parametrize(("width", "caption"), [(105, None), (106, CAPTIONS["replay"])])
async def test_the_first_tick_before_the_first_layout_knows_the_room_for_the_map(early_ticks, width, caption):
    app, ticks = early_ticks
    async with app.run_test(size=(width, 40)) as pilot:
        await pilot.press("l")
        await wait_until(pilot, lambda: len(ticks) == 1, "the first tick")

    assert ticks == [(0, caption)]


@pytest.mark.parametrize(("before", "after", "caption"), [(106, 105, None), (105, 106, CAPTIONS["replay"])])
async def test_the_first_tick_after_a_return_knows_the_new_room_for_the_map(early_ticks, before, after, caption):
    app, ticks = early_ticks
    async with app.run_test(size=(before, 40)) as pilot:
        await pilot.press("l")
        await wait_until(pilot, lambda: len(ticks) == 1, "the first tick")
        await pilot.press("s")
        await pilot.resize_terminal(after, 40)
        await pilot.press("l")
        await wait_until(pilot, lambda: len(ticks) == 2, "the first tick after the return")

    assert ticks[1] == (after, caption)


@pytest.mark.parametrize("state", QUIET_STATES)
async def test_a_narrower_terminal_hides_the_map_pane_without_a_new_tick(show_map, state):
    async with show_map(state, 106) as (app, pilot):
        before = layout_of(app)

        await resize(app, pilot, 105)

        assert (before, layout_of(app)) == (BESIDE, ALONE)


@pytest.mark.parametrize("state", QUIET_STATES)
async def test_a_wider_terminal_shows_the_complete_map_pane_without_a_new_tick(show_map, state):
    title, bottom = QUIET_STATES[state]
    async with show_map(state, 105) as (app, pilot):
        _, pane = panes(app)
        before = layout_of(app)

        await resize(app, pilot, 106)

        assert (before, layout_of(app)) == (ALONE, BESIDE)
        assert pane.border_title == title
        assert caption_row(app, pane).endswith(bottom)


async def test_the_map_pane_follows_each_resize_across_the_limit(show_map):
    layouts = []
    async with show_map("replay finished", 106) as (app, pilot):
        for width in (105, 106, 105, 106):
            await resize(app, pilot, width)
            layouts.append(layout_of(app))

    assert layouts == [ALONE, BESIDE, ALONE, BESIDE]


async def test_a_narrower_terminal_hides_the_map_pane_before_it_draws_a_cut_one(show_map):
    async with show_map("replay finished", 130) as (app, pilot):
        cuts = record_cuts(app)

        await resize(app, pilot, 105)

    assert set(cuts) == {False}


async def test_a_narrower_terminal_never_shows_a_map_pane_that_the_key_panel_hides(show_map):
    async with show_map("replay finished", 150) as (app, pilot):
        await open_key_panel(app, pilot)
        cuts = record_cuts(app)

        await resize(app, pilot, 149)

    assert set(cuts) == {False}


async def test_a_narrower_terminal_hides_the_map_pane_behind_the_command_palette_too(show_map):
    async with show_map("replay finished", 106) as (app, pilot):
        table, pane = panes(app)
        await pilot.press("ctrl+p")
        await wait_until(pilot, lambda: app.screen is not table.screen, "the command palette")

        await resize(app, pilot, 105)
        await wait_until(pilot, lambda: table.region.width == 80, "the wide tower behind the command palette")

        assert pane.display is False


@pytest.mark.parametrize(("width", "beside_the_key_panel"), [(120, ALONE), (200, BESIDE)], ids=["120", "200"])
async def test_an_open_key_panel_hides_the_map_pane_only_when_the_rest_is_too_narrow(
    show_map, width, beside_the_key_panel
):
    async with show_map("replay finished", width) as (app, pilot):
        row = app.screen.query_one("#live-body")

        await open_key_panel(app, pilot)
        while_open = layout_of(app)
        app.action_hide_help_panel()
        await wait_until(pilot, lambda: row.region.width == width, "no Keys panel")
        await pilot.pause()

        assert (while_open, layout_of(app)) == (beside_the_key_panel, BESIDE)


async def test_a_wider_terminal_shows_the_text_of_the_map_pane_with_its_title():
    script = edited_snapshot_script(circuit_key_edit(71), WaitFor(asyncio.Event()))
    rig = make_screen_rig(Conn(script=script))
    async with rig.app.run_test(size=(105, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        _, pane = panes(rig.app)

        await resize(rig.app, pilot, 106)

        assert layout_of(rig.app) == BESIDE
        assert pane.border_title == "Track"
        assert str(pane.content) == notices.MAP_NO_CIRCUIT


async def test_a_wider_terminal_shows_no_pane_for_a_recording_with_no_car_positions(injected_store, recording_with):
    _conn, _client, store, _requests = injected_store
    recording = recording_with()
    (recording / "location.json").unlink()
    (recording / "location_all.json").unlink()
    async with replay(80, store, recording) as (app, pilot):
        await resize(app, pilot, 120)

        assert layout_of(app) == ALONE


async def test_a_resize_while_a_replay_loads_again_shows_no_old_map(show_map):
    async with show_map("replay", 120) as (app, pilot):
        await pilot.press("s")
        await pilot.pause()
        await pilot.press("l")
        await pilot.pause()

        await resize(app, pilot, 80)
        await resize(app, pilot, 120)

        assert str(app.screen.query_one("#live-status", Static).content) == "Loading replay…"
        assert [pane.display for pane in panes(app)] == [False, False]


async def test_a_resize_keeps_the_cursor_and_the_scroll_position_of_the_tower(show_map):
    async with show_map("replay finished", 120) as (app, pilot):
        await resize(app, pilot, 120, height=14)
        table, _ = panes(app)
        table.move_cursor(row=15)
        await pilot.pause()
        places = [(table.cursor_row, table.scroll_y)]

        for width in (140, 105, 106):
            await resize(app, pilot, width, height=14)
            places.append((table.cursor_row, table.scroll_y))

        assert places[0][1] > 0
        assert places == [places[0]] * 4


@pytest.mark.parametrize("height", MAP_ROWS)
@pytest.mark.parametrize("mode", CAPTIONS)
async def test_the_pane_holds_a_complete_map_and_its_caption_at_each_height(show_map, circuits, mode, height):
    async with show_map(mode, 120, height) as (app, _pilot):
        rows = map_pane_rows(app)

    assert complete_map_rows(rows, circuits[mode]) == MAP_ROWS[height]
    assert rows[-1].endswith(f" {CAPTIONS[mode]} ─╯")


async def test_a_terminal_of_24_rows_shows_the_whole_circuit_of_the_demo(show_map):
    async with show_map("replay", 120, 24) as (app, _pilot):
        rows = map_pane_rows(app)

    assert tuple(row[1:-1] for row in rows[1:-1]) == EXPECTED_LOW_MAP_T0


async def test_a_terminal_of_24_rows_shows_the_complete_pane_of_a_text():
    script = edited_snapshot_script(circuit_key_edit(71), WaitFor(asyncio.Event()))
    rig = make_screen_rig(Conn(script=script))
    async with rig.app.run_test(size=(120, 24)) as pilot:
        await show_tower(rig, pilot, 22)
        rows = map_pane_rows(rig.app)

    assert "".join(row[-1] for row in rows) == "╮" + "│" * 19 + "╯"
    assert rows[1][1:-1].rstrip() == notices.MAP_NO_CIRCUIT


async def test_the_pane_draws_a_car_that_moved_when_its_title_stays():
    # The screen sets the title after each map, and Textual draws the pane again for a title too. This pane has no title.
    circuit = TrackMap([MapPoint(x, y) for x in (0, 100) for y in range(101)])
    pane = MapPane()
    pane.styles.height = 1
    app: App[None] = App()
    async with app.run_test(size=(56, 1)) as pilot:
        await app.mount(pane)
        pane.show_map(circuit, {4: MapPoint(0, 0)}, {})
        await pilot.pause()
        first = pane_rows(app, pane)

        pane.show_map(circuit, {4: MapPoint(100, 0)}, {})
        await pilot.pause()

        assert pane_rows(app, pane) == ["⡇●".center(56, BLANK)]
    assert first == ["●⢸".center(56, BLANK)]


@pytest.mark.parametrize(("before", "after"), [(37, 24), (24, 37)], ids=["lower", "higher"])
@pytest.mark.parametrize(("state", "mode"), [("live stopped", "live"), ("replay finished", "replay")])
async def test_a_new_height_gives_the_map_of_a_fresh_start_from_the_first_layout_on(
    show_map, circuits, state, mode, before, after
):
    # No tick comes after these two states, so the resize alone must draw the map.
    async with show_map(state, 120, after) as (app, _pilot):
        fresh = map_pane_rows(app)
    async with show_map(state, 120, before) as (app, pilot):
        drawn = record_map_panes(app)

        await resize(app, pilot, 120, after)

        assert map_pane_rows(app) == fresh
    assert complete_map_rows(fresh, circuits[mode]) == MAP_ROWS[after]
    assert len(drawn) > 0
    assert [rows for rows in drawn if rows != fresh] == []


async def test_a_tall_header_takes_two_rows_from_the_map_and_cuts_nothing(show_map, circuits):
    # A click on the header of Textual makes it 3 rows high. The terminal keeps its size, so it sends no resize.
    async with show_map("replay finished", 120, 37) as (app, pilot):
        header = app.screen.query_one("Header")

        await pilot.click("HeaderTitle")
        await wait_until(pilot, lambda: header.region.height == 3, "a tall header")
        await pilot.pause()
        rows = map_pane_rows(app)

    assert complete_map_rows(rows, circuits["replay"]) == 30
    assert rows[-1].endswith(QUIET_STATES["replay finished"][1])


async def test_a_terminal_of_each_lower_height_shows_a_complete_map_or_no_map_row(show_map, circuits):
    async with show_map("replay finished", 120, 24) as (app, pilot):
        first = map_pane_rows(app)
        counts = {}
        for height in range(23, 5, -1):
            await resize(app, pilot, 120, height)
            counts[height] = complete_map_rows(map_pane_rows(app), circuits["replay"])
        # A terminal of 5 rows and less has no row for the map. An error while Textual draws comes out of `run_test`.
        for height in (5, 4, 3, 2, 1, 24):
            await resize(app, pilot, 120, height)

        assert map_pane_rows(app) == first
    assert counts == {height: height - 5 for height in range(23, 5, -1)}


def test_the_live_page_names_the_smallest_height_that_shows_the_map_in_full_size():
    page = " ".join(LIVE_PAGE.read_text(encoding="utf-8").split())
    full_size = min(height for height, rows in MAP_ROWS.items() if rows == 32)

    assert f"For its full size, the map needs a terminal of at least {full_size} rows." in page
    assert f"a terminal of {min(MAP_ROWS)} rows still shows the complete circuit" in page


@pytest.mark.parametrize("pane", ["#live-table", "#live-map", "#live-status"])
async def test_a_resize_after_a_pane_left_the_screen_raises_nothing(show_map, pane):
    # Textual removes the panes before the screen when the app exits, so a late resize can find a pane gone. An error
    # in the handler of the screen comes out of `run_test`.
    async with show_map("live", 120) as (app, pilot):
        await app.screen.query_one(pane).remove()

        await resize(app, pilot, 80)
