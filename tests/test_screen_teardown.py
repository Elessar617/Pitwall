"""The live workers end quietly when the app exits: a tick after the table left the DOM raises nothing."""

import asyncio
from pathlib import Path

import httpx
import pytest
from f1feed_fakes import Conn, WaitFor
from feed_live_fakes import (
    feed_screen,
    head_script,
    heartbeat_after,
    make_screen_rig,
    show_tower,
)
from live_screen_fakes import SleepGate, wait_until
from textual.widgets import DataTable, Static
from textual.worker import Worker, WorkerState

from pitwall.app import PitwallApp
from pitwall.config import AppConfig
from pitwall.screens.live_timing import LiveTimingScreen

# The season client of the replay app gets this transport, so no request leaves the process.
NO_NETWORK = httpx.MockTransport(lambda request: httpx.Response(404))
# A run of the teardown gap repeats this many times, because the gap depends on the event order.
GAP_RUNS = 5
# The hold of the teardown gap waits at most this many seconds. It is a guard and decides nothing.
HOLD_GUARD_S = 5


def replay_app(replay_dir: Path, db_dir: Path, replay_sleep) -> PitwallApp:
    """Build the app with a replay screen. The replay waits on `replay_sleep` between ticks."""
    config = AppConfig(season=2026, db_path=str(db_dir / "cache.db"), replay_dir=str(replay_dir), replay_speed=60.0)
    return PitwallApp(config, transport=NO_NETWORK, replay_sleep=replay_sleep)


def live_worker(app) -> Worker:
    """Return the one worker of the live screen. Both screens start it in the group `live-replay`."""
    (worker,) = [candidate for candidate in app.workers if candidate.group == "live-replay"]
    return worker


async def test_the_replay_worker_ends_when_the_table_leaves_the_dom(excerpt_dir, tmp_path):
    gate = SleepGate()
    app = replay_app(excerpt_dir, tmp_path, gate.sleep)
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            await pilot.press("l")
            await wait_until(pilot, lambda: len(gate.history) >= 1, "first replay wait")
            worker = live_worker(app)
            await app.screen.query_one("#live-table", DataTable).remove()

            gate.release()
            await wait_until(pilot, lambda: worker.is_finished, "the replay worker ends")

            assert worker.state == WorkerState.SUCCESS
            assert worker.error is None
    finally:
        gate.release(10)


async def test_the_feed_worker_ends_when_the_table_leaves_the_dom():
    gate = asyncio.Event()
    rig = make_screen_rig(Conn(script=head_script(WaitFor(gate), heartbeat_after(1), WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        table = await show_tower(rig, pilot, 22)
        worker = live_worker(rig.app)
        await table.remove()

        gate.set()
        await wait_until(pilot, lambda: worker.is_finished, "the feed worker ends")

        assert worker.state == WorkerState.SUCCESS
        assert worker.error is None


async def test_refresh_age_returns_when_the_status_has_left_the_dom():
    rig = make_screen_rig(Conn(script=head_script(WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        screen = feed_screen(rig)
        await screen.query_one("#live-status", Static).remove()

        assert screen._refresh_age() is None


class Gap:
    """The events of one teardown gap. `gone` is set when the table left the DOM, and `ticked` when a worker drew."""

    def __init__(self) -> None:
        self.gone = asyncio.Event()
        self.ticked = asyncio.Event()


def hold_the_gap(monkeypatch, gap: Gap) -> None:
    """Keep the task of the table alive until a worker ticks after the table left the DOM, so the gap is certain.

    The patch wraps the private `DataTable._message_loop_exit` of Textual 8.2.7. A rename fails the test loudly.
    """
    original_exit = DataTable._message_loop_exit
    original_refresh = LiveTimingScreen._refresh_display

    async def held_exit(self: DataTable) -> None:
        is_table = self.id == "live-table"
        await original_exit(self)
        if is_table:
            gap.gone.set()
            await asyncio.wait_for(gap.ticked.wait(), HOLD_GUARD_S)

    def traced_refresh(self: LiveTimingScreen) -> None:
        try:
            original_refresh(self)
        finally:
            if gap.gone.is_set():
                gap.ticked.set()

    monkeypatch.setattr(DataTable, "_message_loop_exit", held_exit)
    monkeypatch.setattr(LiveTimingScreen, "_refresh_display", traced_refresh)


async def replay_run(gap: Gap, replay_dir: Path, db_dir: Path) -> None:
    """Show the replay, stop it at its third wait, and exit the app. The replay ticks again once the table is gone."""
    calls = 0

    async def replay_wait(_seconds: float) -> None:
        nonlocal calls
        calls += 1
        if calls >= 3:
            await asyncio.wait_for(gap.gone.wait(), HOLD_GUARD_S)

    db_dir.mkdir()
    app = replay_app(replay_dir, db_dir, replay_wait)
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.press("l")
        await wait_until(pilot, lambda: calls >= 3, "the third replay wait")


async def feed_run(gap: Gap) -> None:
    """Show the feed screen, hold the feed until the table is gone, and exit the app. A heartbeat then gives a tick."""
    script = head_script(WaitFor(gap.gone), heartbeat_after(1), WaitFor(asyncio.Event()))
    rig = make_screen_rig(Conn(script=script))
    async with rig.app.run_test(size=(100, 30)) as pilot:
        await show_tower(rig, pilot, 22)


@pytest.mark.parametrize("screen", ["replay", "feed"])
async def test_a_tick_in_the_teardown_gap_raises_nothing(monkeypatch, excerpt_dir, tmp_path, screen):
    # Bound: GAP_RUNS runs, one after the other.
    for run in range(GAP_RUNS):
        gap = Gap()
        with monkeypatch.context() as patch:
            hold_the_gap(patch, gap)
            if screen == "replay":
                await replay_run(gap, excerpt_dir, tmp_path / f"run-{run}")
            else:
                await feed_run(gap)

        assert gap.ticked.is_set()
