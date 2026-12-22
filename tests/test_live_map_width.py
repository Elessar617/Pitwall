"""The map pane of the Live screen shows only when the terminal has room for all of it (live feed and replay)."""

import asyncio
import contextlib
from pathlib import Path

import pytest
from f1feed_fakes import Conn, Drop, WaitFor
from feed_live_fakes import (
    circuit_key_edit,
    edited_snapshot_script,
    make_screen_rig,
    parts_of,
    show_tower,
    timing_only_script,
)
from live_screen_fakes import SleepGate, caption_row, right_border, wait_until
from textual.widgets import DataTable, Static

from pitwall.app import PitwallApp
from pitwall.config import AppConfig
from pitwall.feedsource import notices
from pitwall.screens.live_timing import MAP_MIN_SPLIT_WIDTH

LIVE_PAGE = Path(__file__).resolve().parents[1] / "www" / "features" / "live.md"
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


@contextlib.asynccontextmanager
async def live_feed(width, *, stopped=False):
    """Show the live feed at `width` columns, up to its last timing change. No tick follows.

    The feed then waits. When `stopped` is true, the feed ends there, and the server refuses the next connection.
    """
    if stopped:
        rig = make_screen_rig(Conn(script=timing_only_script(Drop())), Conn(negotiate_status=403))
    else:
        rig = make_screen_rig(Conn(script=timing_only_script(WaitFor(asyncio.Event()))))
    last_status = "Live stopped" if stopped else "data to 13:45:38"
    async with rig.app.run_test(size=(width, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        status, _, _ = parts_of(rig)
        if stopped:
            (await rig.sleep.arrived(2.0)).release()
        await wait_until(pilot, lambda: last_status in str(status.content), last_status)
        yield rig.app, pilot


@contextlib.asynccontextmanager
async def replay(width, store, replay_dir, *, finished=False):
    """Show the first tick of a replay at `width` columns, or its end when `finished` is true. No tick follows."""
    gate = SleepGate()
    config = AppConfig(season=2026, replay_dir=str(replay_dir), replay_speed=60.0)
    app = PitwallApp(config=config, store=store, replay_sleep=gate.sleep)
    try:
        async with app.run_test(size=(width, 40)) as pilot:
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

    def _show(state, width):
        if state.startswith("live"):
            return live_feed(width, stopped=state == "live stopped")
        return replay(width, store, excerpt_dir, finished=state == "replay finished")

    return _show


def panes(app):
    return app.screen.query_one("#live-table", DataTable), app.screen.query_one("#live-map", Static)


def layout_of(app) -> tuple[bool, int, str]:
    """Return whether the map pane shows, the width of the tower, and the right border of the pane on the terminal."""
    table, pane = panes(app)
    return pane.display, table.region.width, right_border(app, pane) if pane.display else ""


async def resize(app, pilot, width, height=40) -> None:
    """Give the terminal a new size, and wait until the screen has a layout of this width.

    `region` comes from the last layout. `size` is the size of the terminal, so it is new before the layout.
    """
    await pilot.resize_terminal(width, height)
    await wait_until(pilot, lambda: app.screen.region.width == width, f"a layout of {width} columns")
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


@pytest.mark.parametrize("pane", ["#live-table", "#live-map", "#live-status"])
async def test_a_resize_after_a_pane_left_the_screen_raises_nothing(show_map, pane):
    # Textual removes the panes before the screen when the app exits, so a late resize can find a pane gone. An error
    # in the handler of the screen comes out of `run_test`.
    async with show_map("live", 120) as (app, pilot):
        await app.screen.query_one(pane).remove()

        await resize(app, pilot, 80)
