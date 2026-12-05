from live_screen_fakes import SleepGate, wait_until
from textual.widgets import DataTable, Static

from pitwall.app import PitwallApp
from pitwall.config import AppConfig
from pitwall.screens.live_timing import LiveTimingScreen
from pitwall.screens.live_views import VIEWS


def view_index(app) -> int:
    screen = app.screen
    assert isinstance(screen, LiveTimingScreen)
    return screen.view_index


def parts(app):
    status = str(app.screen.query_one("#live-status", Static).content)
    table = app.screen.query_one("#live-table", DataTable)
    map_widget = app.screen.query_one("#live-map", Static)
    return status, table, map_widget


async def leave_and_return(app, pilot) -> None:
    await pilot.press("s")
    await pilot.pause()
    await pilot.press("l")
    await pilot.pause()


async def test_return_to_a_replay_runs_it_again_from_its_start(injected_store, excerpt_dir):
    _conn, _client, store, _requests = injected_store
    gate = SleepGate()
    app = PitwallApp(
        config=AppConfig(season=2026, replay_dir=str(excerpt_dir), replay_speed=60.0),
        store=store,
        replay_sleep=gate.sleep,
    )
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            await pilot.press("l")
            await wait_until(pilot, lambda: len(gate.history) >= 1, "first replay sleep")
            gate.release()
            await wait_until(pilot, lambda: len(gate.history) >= 2, "second replay sleep")
            first_status = parts(app)[0]
            assert first_status.startswith("Replay ")

            await leave_and_return(app, pilot)
            await wait_until(pilot, lambda: len(gate.history) >= 3, "replay sleep after the return")
            assert parts(app)[0] == "Loading replay…"
            gate.release()
            await wait_until(pilot, lambda: len(gate.history) >= 4, "second tick after the return")

            assert parts(app)[0] == first_status
    finally:
        gate.release(10)


async def test_return_without_a_mode_changes_nothing(injected_store):
    _conn, _client, store, _requests = injected_store
    app = PitwallApp(config=AppConfig(season=2026), store=store)
    async with app.run_test(size=(120, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await pilot.press("l")
        await pilot.pause()
        before = parts(app)[0]
        await leave_and_return(app, pilot)

        assert before == "No live session — start pitwall with --live or --replay <fixtures-dir>."
        assert parts(app)[0] == before


async def test_view_choice_survives_a_return_to_a_replay(injected_store, excerpt_dir):
    _conn, _client, store, _requests = injected_store
    gate = SleepGate()
    app = PitwallApp(
        config=AppConfig(season=2026, replay_dir=str(excerpt_dir), replay_speed=60.0),
        store=store,
        replay_sleep=gate.sleep,
    )
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            await pilot.press("l")
            await wait_until(pilot, lambda: len(gate.history) >= 1, "first replay sleep")
            gate.release()
            await wait_until(pilot, lambda: len(gate.history) >= 2, "second replay sleep")
            await pilot.press("v")
            await pilot.pause()
            chosen = view_index(app)
            assert chosen != 0

            await leave_and_return(app, pilot)
            await wait_until(pilot, lambda: len(gate.history) >= 3, "replay sleep after the return")
            gate.release()
            await wait_until(pilot, lambda: len(gate.history) >= 4, "second tick after the return")

            assert view_index(app) == chosen
            assert parts(app)[0].endswith(f"view: {VIEWS[chosen].label}")
    finally:
        gate.release(10)
