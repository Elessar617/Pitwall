import asyncio

from live_screen_fakes import OpenF1Server, SleepGate, build_app, open_live, wait_until
from textual.widgets import DataTable, Static

from pitwall.app import PitwallApp
from pitwall.config import AppConfig
from pitwall.screens.live_timing import LiveTimingScreen
from pitwall.screens.live_views import VIEWS

CONNECTING = "Connecting to live session…"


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


async def test_first_show_sends_one_discovery_and_starts_one_worker(injected_store, excerpt_dir):
    _conn, _client, store, _requests = injected_store
    server = OpenF1Server(excerpt_dir)
    gate = SleepGate()
    app = build_app(store, server, gate)
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await open_live(app, pilot)
            await wait_until(pilot, lambda: len(gate.history) >= 1, "first poll sleep")
            for _ in range(10):
                await pilot.pause()

            assert server.count("sessions") == 1
            assert len(gate.history) == 1
    finally:
        gate.release(10)


async def test_return_to_live_screen_starts_discovery_and_ticks_again(injected_store, excerpt_dir):
    _conn, _client, store, _requests = injected_store
    server = OpenF1Server(excerpt_dir)
    gate = SleepGate()
    app = build_app(store, server, gate)
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await open_live(app, pilot)
            await wait_until(pilot, lambda: len(gate.history) >= 1, "first poll sleep")
            gate.release()
            await wait_until(pilot, lambda: len(gate.history) >= 2, "second poll sleep")
            status, table, _map = parts(app)
            assert status == "Live · data to 20:32:29 UTC"
            assert table.display is True
            pacer = app.openf1_pacer
            used_before = len(pacer.history)
            assert used_before > 0

            server.serve_streams_again()
            server.sessions_gate = asyncio.Event()
            await leave_and_return(app, pilot)
            await wait_until(pilot, lambda: server.count("sessions") == 2, "second discovery")
            status, table, map_widget = parts(app)

            assert status == CONNECTING
            assert table.display is False
            assert map_widget.display is False
            assert app.openf1_pacer is pacer

            server.sessions_gate.set()
            await wait_until(pilot, lambda: len(gate.history) >= 3, "poll sleep of the new worker")
            gate.release()
            await wait_until(pilot, lambda: len(gate.history) >= 4, "tick of the new worker")
            status, table, _map = parts(app)

            assert status.startswith("Live · data to ")
            assert table.display is True
            assert len(pacer.history) > used_before
    finally:
        gate.release(10)


async def test_leaving_the_screen_stops_all_requests(injected_store, excerpt_dir):
    _conn, _client, store, _requests = injected_store
    server = OpenF1Server(excerpt_dir)
    gate = SleepGate()
    app = build_app(store, server, gate)
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await open_live(app, pilot)
            await wait_until(pilot, lambda: len(gate.history) >= 1, "first poll sleep")
            await pilot.press("s")
            await pilot.pause()
            sent = len(server.requests)
            gate.release(5)
            for _ in range(10):
                await pilot.pause()

            assert len(server.requests) == sent
    finally:
        gate.release(10)


async def test_return_after_a_refused_discovery_starts_discovery_again(injected_store, excerpt_dir):
    _conn, _client, store, _requests = injected_store
    server = OpenF1Server(excerpt_dir)
    server.sessions_statuses = [403, 200]
    gate = SleepGate()
    app = build_app(store, server, gate)
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await open_live(app, pilot)
            await app.screen.workers.wait_for_complete()
            await pilot.pause()
            assert parts(app)[0].startswith("Live unavailable — OpenF1 refused access")

            await leave_and_return(app, pilot)
            await wait_until(pilot, lambda: len(gate.history) >= 1, "poll sleep after the return")

            assert server.count("sessions") == 2
            assert parts(app)[0] == "Live: Race — waiting for data…"
    finally:
        gate.release(10)


async def test_return_after_the_session_ended_starts_discovery_again(injected_store, excerpt_dir):
    _conn, _client, store, _requests = injected_store
    server = OpenF1Server(excerpt_dir)
    server.data_status = 403
    gate = SleepGate()
    app = build_app(store, server, gate)
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await open_live(app, pilot)
            await wait_until(pilot, lambda: len(gate.history) >= 1, "first poll sleep")
            gate.release()
            await app.screen.workers.wait_for_complete()
            await pilot.pause()
            assert parts(app)[0].startswith("Live stopped")

            await leave_and_return(app, pilot)
            await wait_until(pilot, lambda: server.count("sessions") == 2, "second discovery")
    finally:
        gate.release(10)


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
