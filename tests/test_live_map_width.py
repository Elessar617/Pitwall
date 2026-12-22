"""The map pane of the Live screen shows only when the terminal has room for all of it (live feed and replay)."""

import asyncio
import contextlib

import pytest
from f1feed_fakes import Conn, WaitFor
from feed_live_fakes import make_screen_rig, parts_of, show_tower, timing_only_script
from live_screen_fakes import SleepGate, caption_row, right_border, wait_until
from textual.widgets import DataTable, Static

from pitwall.app import PitwallApp
from pitwall.config import AppConfig
from pitwall.screens.live_timing import MAP_MIN_SPLIT_WIDTH

# The complete right border of the pane: two corners and the 32 rows of the map.
BORDER = "╮" + "│" * 32 + "╯"
CAPTIONS = {"live": "Yas Marina Circuit · 13:45:38 UTC", "replay": "Montreal · 20:30:00 UTC"}


@contextlib.asynccontextmanager
async def live_feed(width):
    """Show the live feed at `width` columns, up to its last timing change. The feed then waits, so no tick follows."""
    rig = make_screen_rig(Conn(script=timing_only_script(WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(width, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        status, _, _ = parts_of(rig)
        await wait_until(pilot, lambda: "data to 13:45:38" in str(status.content), "the last timing change")
        yield rig.app


@contextlib.asynccontextmanager
async def replay(width, store, replay_dir):
    """Show the first tick of a replay at `width` columns. The replay then waits, so no tick follows."""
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
            await pilot.pause()
            yield app
    finally:
        gate.release(10)


@pytest.fixture
def show_map(injected_store, excerpt_dir):
    """Return a function that shows the Live screen with a map: `live` is the feed, and `replay` is the demo recording."""
    _conn, _client, store, _requests = injected_store

    def _show(mode, width):
        return live_feed(width) if mode == "live" else replay(width, store, excerpt_dir)

    return _show


def panes(app):
    return app.screen.query_one("#live-table", DataTable), app.screen.query_one("#live-map", Static)


@pytest.mark.parametrize("mode", CAPTIONS)
async def test_the_tower_stands_alone_at_105_columns(show_map, mode):
    async with show_map(mode, 105) as app:
        table, pane = panes(app)

        assert pane.display is False
        assert table.region.width == 80


@pytest.mark.parametrize(("mode", "caption"), CAPTIONS.items())
async def test_the_map_pane_is_complete_at_106_columns(show_map, mode, caption):
    async with show_map(mode, 106) as app:
        table, pane = panes(app)

        assert table.region.width == 48
        assert right_border(app, pane) == BORDER
        assert caption_row(app, pane).endswith(f" {caption} ─╯")


async def test_the_limit_is_the_sum_of_the_two_widths_in_the_style_sheet(show_map):
    # The limit does not decide here: 200 columns are enough for each width that a later change can give.
    async with show_map("live", 200) as app:
        widths = [pane.styles.width.cells for pane in panes(app)]

    assert sum(widths) == MAP_MIN_SPLIT_WIDTH
