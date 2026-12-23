"""The live workers end quietly when the app exits: a tick after the table left the DOM raises nothing."""

import asyncio
from pathlib import Path

import httpx
import pytest
from f1feed_fakes import GUARD_S, Conn, WaitFor
from feed_live_fakes import (
    feed_screen,
    head_script,
    heartbeat_after,
    make_screen_rig,
    show_tower,
)
from live_screen_fakes import SleepGate, wait_until
from textual.screen import Screen
from textual.widgets import DataTable, Static
from textual.worker import Worker, WorkerState

from pitwall.app import PitwallApp
from pitwall.config import AppConfig
from pitwall.screens.live_timing import LiveTimingScreen

# The season client of the replay app gets this transport, so no request leaves the process.
NO_NETWORK = httpx.MockTransport(lambda request: httpx.Response(404))
# A run of the teardown gap repeats this many times, because the gap depends on the event order.
GAP_RUNS = 5


def replay_app(replay_dir: Path, db_dir: Path, replay_sleep) -> PitwallApp:
    """Build the app with a replay screen. The replay waits on `replay_sleep` between ticks."""
    config = AppConfig(season=2026, db_path=str(db_dir / "cache.db"), replay_dir=str(replay_dir), replay_speed=60.0)
    return PitwallApp(config, transport=NO_NETWORK, replay_sleep=replay_sleep)


def live_worker(app) -> Worker:
    """Return the one worker of the live screen. Both screens start it in the group `live-replay`."""
    (worker,) = [candidate for candidate in app.workers if candidate.group == "live-replay"]
    return worker


# The panes of the live screens, and the row of the tower and the map. A test removes one of them while a worker waits.
PANES = {"table": "#live-table", "status": "#live-status", "map": "#live-map", "row": "#live-body"}


@pytest.mark.parametrize("pane", PANES)
async def test_a_removed_pane_does_not_stop_the_replay_worker(excerpt_dir, tmp_path, pane):
    gate = SleepGate()
    app = replay_app(excerpt_dir, tmp_path, gate.sleep)
    worker = None
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            await pilot.press("l")
            await wait_until(pilot, lambda: len(gate.history) >= 1, "first replay wait")
            worker = live_worker(app)
            await app.screen.query_one(PANES[pane]).remove()

            gate.release()
            await wait_until(pilot, lambda: len(gate.history) >= 2, "a replay wait after the removal")

            assert worker.state == WorkerState.RUNNING
            assert worker.error is None
    finally:
        gate.release(10)

    assert worker is not None
    assert worker.is_finished
    # Quiet end: Textual cancels the worker at the exit, and a cancel is no error.
    assert worker.state in (WorkerState.SUCCESS, WorkerState.CANCELLED)


@pytest.mark.parametrize("pane", PANES)
async def test_a_removed_pane_does_not_stop_the_feed_worker(pane):
    first, second = asyncio.Event(), asyncio.Event()
    script = head_script(
        WaitFor(first), heartbeat_after(1), WaitFor(second), heartbeat_after(2), WaitFor(asyncio.Event())
    )
    rig = make_screen_rig(Conn(script=script))
    worker = None
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        screen = feed_screen(rig)
        worker = live_worker(rig.app)
        await screen.query_one(PANES[pane]).remove()
        before = screen._status_base

        first.set()
        await wait_until(pilot, lambda: screen._status_base != before, "the tick after the removal")
        after_first = screen._status_base
        second.set()
        await wait_until(pilot, lambda: screen._status_base != after_first, "a further tick")

        assert worker.state == WorkerState.RUNNING
        assert worker.error is None

    assert worker.is_finished
    assert worker.state in (WorkerState.SUCCESS, WorkerState.CANCELLED)


async def test_a_screen_is_closing_only_when_textual_prunes_it():
    rig = make_screen_rig(Conn(script=head_script(WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        screen = feed_screen(rig)
        running = screen._is_closing()
        await rig.app.push_screen(Screen())
        await pilot.pause()
        covered = screen._is_closing()
        await rig.app.pop_screen()
        await pilot.pause()
        await screen.query_one("#live-map").remove()
        removed = screen._is_closing()

    assert (running, covered, removed) == (False, False, False)
    assert screen._is_closing()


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
            await asyncio.wait_for(gap.ticked.wait(), GUARD_S)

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
            await asyncio.wait_for(gap.gone.wait(), GUARD_S)

    db_dir.mkdir()
    app = replay_app(replay_dir, db_dir, replay_wait)
    async with app.run_test(size=(120, 30)) as pilot:
        await pilot.press("l")
        await wait_until(pilot, lambda: calls >= 3, "the third replay wait")
        # The map pane must show, so the late tick draws it too.
        assert app.screen.query_one("#live-map", Static).display is True


async def feed_run(gap: Gap) -> None:
    """Show the feed screen, hold the feed until the table is gone, and exit the app. A heartbeat then gives a tick."""
    script = head_script(WaitFor(gap.gone), heartbeat_after(1), WaitFor(asyncio.Event()))
    rig = make_screen_rig(Conn(script=script))
    async with rig.app.run_test(size=(120, 30)) as pilot:
        await show_tower(rig, pilot, 22)
        assert rig.app.screen.query_one("#live-map", Static).display is True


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
