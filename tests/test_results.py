import asyncio
import datetime as _dt

import httpx
from conftest import FIXED_NOW
from textual.widgets import DataTable, Static

from pitwall.api.jolpica import JolpicaClient
from pitwall.app import PitwallApp
from pitwall.cache.store import SeasonStore
from pitwall.config import AppConfig
from pitwall.screens.results import (
    ResultsScreen,
)

# ---- Integration / TUI tests (AC-6, AC-7, AC-12 a/b/c) ----


async def test_loaded_rounds_list(injected_store):
    _conn, client, store, _requests = injected_store
    app = PitwallApp(config=AppConfig(season=2026), store=store, now=lambda: FIXED_NOW)
    async with app.run_test(size=(80, 24)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await pilot.press("r")
        await pilot.pause()

        screen = app.screen
        assert isinstance(screen, ResultsScreen)

        status = screen.query_one("#results-status", Static)
        rounds_table = screen.query_one("#results-rounds-table", DataTable)

        assert status.display is False
        assert rounds_table.display is True

        labels = [str(col.label) for col in rounds_table.columns.values()]
        assert labels == ["Rnd", "Race"]
        assert rounds_table.row_count == 22

        # Row 0 cells equal exactly 1, Australian Grand Prix
        assert [str(c) for c in rounds_table.get_row_at(0)] == ["1", "Australian Grand Prix"]
        # row 5 equals 6, Monaco Grand Prix
        assert [str(c) for c in rounds_table.get_row_at(5)] == ["6", "Monaco Grand Prix"]
        # row 21 equals 22, Abu Dhabi Grand Prix
        assert [str(c) for c in rounds_table.get_row_at(21)] == ["22", "Abu Dhabi Grand Prix"]

        # The cursor row is 5
        assert rounds_table.cursor_row == 5

    await client.aclose()


def _check_the_monaco_result_rows(results_table):
    """Check the rows of the Monaco results table."""
    # Row 0 = 1, Andrea Kimi Antonelli, Mercedes, 1, 78, 2:23:31.243, Finished, 25
    assert [str(c) for c in results_table.get_row_at(0)] == [
        "1",
        "Andrea Kimi Antonelli",
        "Mercedes",
        "1",
        "78",
        "2:23:31.243",
        "Finished",
        "25",
    ]
    # row 1 = 2, Lewis Hamilton, Ferrari, 3, 78, +6.271, Finished, 18
    assert [str(c) for c in results_table.get_row_at(1)] == [
        "2",
        "Lewis Hamilton",
        "Ferrari",
        "3",
        "78",
        "+6.271",
        "Finished",
        "18",
    ]
    # row 15 = 16, Carlos Sainz, Williams, 12, 70, —, Retired, 0 (empty-string time → em dash)
    # Note: U+2014 is used for EM_DASH
    assert [str(c) for c in results_table.get_row_at(15)] == [
        "16",
        "Carlos Sainz",
        "Williams",
        "12",
        "70",
        "—",
        "Retired",
        "0",
    ]
    # row 16 = R, Charles Leclerc, Ferrari, 4, 64, —, Retired, 0 (absent Time block)
    assert [str(c) for c in results_table.get_row_at(16)] == [
        "R",
        "Charles Leclerc",
        "Ferrari",
        "4",
        "64",
        "—",
        "Retired",
        "0",
    ]
    # row 21 = R, Max Verstappen, Red Bull, 2, 0, —, Retired, 0
    assert [str(c) for c in results_table.get_row_at(21)] == [
        "R",
        "Max Verstappen",
        "Red Bull",
        "2",
        "0",
        "—",
        "Retired",
        "0",
    ]


async def test_default_round_results_and_url(injected_store):
    _conn, client, store, requests = injected_store
    app = PitwallApp(config=AppConfig(season=2026), store=store, now=lambda: FIXED_NOW)
    async with app.run_test(size=(80, 24)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await pilot.press("r")
        await app.workers.wait_for_complete()
        await pilot.pause()

        screen = app.screen
        assert isinstance(screen, ResultsScreen)

        detail_title = screen.query_one("#results-detail-title", Static)
        detail_status = screen.query_one("#results-detail-status", Static)
        results_table = screen.query_one("#results-table", DataTable)

        # #results-detail-title is displayed with exactly Round 6 — Monaco Grand Prix
        assert detail_title.display is True
        assert str(detail_title.content) == "Round 6 — Monaco Grand Prix"

        # #results-detail-status is hidden
        assert detail_status.display is False

        # #results-table is displayed with exactly the 8 column labels of D3 in order:
        # Pos, Driver, Team, Grid, Laps, Time, Status, Pts
        assert results_table.display is True
        labels = [str(col.label) for col in results_table.columns.values()]
        assert labels == ["Pos", "Driver", "Team", "Grid", "Laps", "Time", "Status", "Pts"]
        assert results_table.row_count == 22

        _check_the_monaco_result_rows(results_table)

        # The request recorder contains exactly one request whose URL path equals /ergast/f1/2026/6/results/
        results_requests = [r for r in requests if "/results" in r.url.path]
        assert len(results_requests) == 1
        assert results_requests[0].url.path == "/ergast/f1/2026/6/results/"

    await client.aclose()


async def test_season_loading_state(db_conn, make_gated_transport):
    requests: list[httpx.Request] = []
    gate = asyncio.Event()
    client = JolpicaClient(transport=make_gated_transport(requests, gate))
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)
    app = PitwallApp(config=AppConfig(season=2026), store=store, now=lambda: FIXED_NOW)
    try:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("r")
            await pilot.pause()

            screen = app.screen
            assert isinstance(screen, ResultsScreen)

            status = screen.query_one("#results-status", Static)
            rounds_table = screen.query_one("#results-rounds-table", DataTable)
            detail_title = screen.query_one("#results-detail-title", Static)
            detail_status = screen.query_one("#results-detail-status", Static)
            results_table = screen.query_one("#results-table", DataTable)

            assert status.display is True
            assert str(status.content) == "Loading results…"

            assert rounds_table.display is False
            assert detail_title.display is False
            assert detail_status.display is False
            assert results_table.display is False

            assert app.sub_title == "season 2026 · loading…"

            gate.set()
            await app.workers.wait_for_complete()
            await pilot.pause()
    finally:
        gate.set()
    await client.aclose()


async def test_season_error_state(db_conn, make_failing_transport):
    requests: list[httpx.Request] = []
    client = JolpicaClient(transport=make_failing_transport(requests))
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)
    app = PitwallApp(config=AppConfig(season=2026), store=store, now=lambda: FIXED_NOW)
    async with app.run_test(size=(80, 24)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await pilot.press("r")
        await pilot.pause()

        screen = app.screen
        assert isinstance(screen, ResultsScreen)

        status = screen.query_one("#results-status", Static)
        rounds_table = screen.query_one("#results-rounds-table", DataTable)
        detail_title = screen.query_one("#results-detail-title", Static)
        detail_status = screen.query_one("#results-detail-status", Static)
        results_table = screen.query_one("#results-table", DataTable)

        assert status.display is True
        assert str(status.content) == "Results unavailable — season load failed."

        assert rounds_table.display is False
        assert detail_title.display is False
        assert detail_status.display is False
        assert results_table.display is False

        assert app.sub_title == "season 2026 · load failed"

    await client.aclose()


async def test_empty_schedule_state(db_conn, jolpica_payload, make_fixture_transport):
    requests: list[httpx.Request] = []
    overrides = {"races": {"MRData": {"total": "0", "RaceTable": {"Races": []}}}}
    client = JolpicaClient(transport=make_fixture_transport(requests, overrides=overrides))
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)
    app = PitwallApp(config=AppConfig(season=2026), store=store, now=lambda: FIXED_NOW)
    async with app.run_test(size=(80, 24)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await pilot.press("r")
        await pilot.pause()

        screen = app.screen
        assert isinstance(screen, ResultsScreen)

        status = screen.query_one("#results-status", Static)
        rounds_table = screen.query_one("#results-rounds-table", DataTable)
        detail_title = screen.query_one("#results-detail-title", Static)
        detail_status = screen.query_one("#results-detail-status", Static)
        results_table = screen.query_one("#results-table", DataTable)

        assert status.display is True
        assert str(status.content) == "No rounds available for season 2026."

        assert rounds_table.display is False
        assert detail_title.display is False
        assert detail_status.display is False
        assert results_table.display is False

    await client.aclose()


async def _check_the_cross_screen_round_trips(pilot, app, screen, rounds_table, results_table):
    """Round-trip through the standings and schedule screens."""
    from pitwall.screens import ScheduleScreen, StandingsScreen

    # (c) cross-screen round-trips: n activates StandingsScreen
    await pilot.press("n")
    await app.workers.wait_for_complete()
    await pilot.pause()
    assert isinstance(app.screen, StandingsScreen)

    # pressing r returns to the same ResultsScreen instance
    await pilot.press("r")
    await pilot.pause()
    assert app.screen is screen
    assert rounds_table.row_count == 22
    assert results_table.row_count == 22

    # (d) pressing s activates ScheduleScreen
    await pilot.press("s")
    await pilot.pause()
    assert isinstance(app.screen, ScheduleScreen)

    # r returns to the same instance again
    await pilot.press("r")
    await pilot.pause()
    assert app.screen is screen


async def test_focus_and_nav_keys(injected_store):
    _conn, client, store, requests = injected_store
    app = PitwallApp(config=AppConfig(season=2026), store=store, now=lambda: FIXED_NOW)

    async with app.run_test(size=(80, 24)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await pilot.press("r")
        await app.workers.wait_for_complete()
        await pilot.pause()

        screen = app.screen
        assert isinstance(screen, ResultsScreen)

        rounds_table = screen.query_one("#results-rounds-table", DataTable)
        results_table = screen.query_one("#results-table", DataTable)

        # (a) rounds-table focus retention
        assert app.focused is rounds_table

        # pressing r again is a no-op (same ResultsScreen instance)
        await pilot.press("r")
        await pilot.pause()
        assert app.screen is screen

        results_requests_before = [r for r in requests if "/results/" in r.url.path]
        assert len(results_requests_before) == 1

        # (b) tab to results table
        await pilot.press("tab")
        await pilot.pause()
        assert app.focused is results_table

        # no-fetch cursor moves in results table
        assert results_table.cursor_row == 0
        await pilot.press("down")
        await pilot.pause()
        assert results_table.cursor_row == 1

        results_requests_after = [r for r in requests if "/results/" in r.url.path]
        assert len(results_requests_after) == 1

        await _check_the_cross_screen_round_trips(pilot, app, screen, rounds_table, results_table)
        # pressing q exits cleanly
        await pilot.press("q")
        await pilot.pause()

    await client.aclose()


async def test_midload_wander_away(db_conn, make_gated_transport):
    from pitwall.screens import ScheduleScreen

    requests = []
    gate = asyncio.Event()
    client = JolpicaClient(transport=make_gated_transport(requests, gate))
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)
    app = PitwallApp(config=AppConfig(season=2026), store=store, now=lambda: FIXED_NOW)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            # (e) press r during load (season-loading state)
            await pilot.press("r")
            await pilot.pause()

            screen = app.screen
            assert isinstance(screen, ResultsScreen)
            status = screen.query_one("#results-status", Static)
            assert status.display is True
            assert str(status.content) == "Loading results…"

            # press s (back to schedule)
            await pilot.press("s")
            await pilot.pause()
            assert isinstance(app.screen, ScheduleScreen)

            # open the gate, await completion
            gate.set()
            await app.workers.wait_for_complete()
            await pilot.pause()

            # app.focused is the schedule screen's #schedule-table (inactive results screen did not steal focus)
            schedule_table = app.screen.query_one("#schedule-table", DataTable)
            assert app.focused is schedule_table

            # pressing r then shows the rounds table populated (22 rows, cursor row 5)
            await pilot.press("r")
            await pilot.pause()
            assert app.screen is screen

            rounds_table = screen.query_one("#results-rounds-table", DataTable)
            assert rounds_table.display is True
            assert rounds_table.row_count == 22
            assert rounds_table.cursor_row == 5

            # and, after awaiting workers, the results table populated (22 rows)
            await app.workers.wait_for_complete()
            await pilot.pause()

            results_table = screen.query_one("#results-table", DataTable)
            assert results_table.display is True
            assert results_table.row_count == 22

    finally:
        gate.set()
        await client.aclose()


async def test_load_completes_on_results_screen(db_conn, make_gated_transport):
    requests = []
    gate = asyncio.Event()
    client = JolpicaClient(transport=make_gated_transport(requests, gate))
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)
    app = PitwallApp(config=AppConfig(season=2026), store=store, now=lambda: FIXED_NOW)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            # (f) press r during load and stay
            await pilot.press("r")
            await pilot.pause()

            screen = app.screen
            assert isinstance(screen, ResultsScreen)

            # open the gate, await completion
            gate.set()
            await app.workers.wait_for_complete()
            await pilot.pause()

            # app.focused is #results-rounds-table — guarded schedule screen did not pull focus
            rounds_table = screen.query_one("#results-rounds-table", DataTable)
            assert app.focused is rounds_table

    finally:
        gate.set()
        await client.aclose()


async def test_preseason_regression(db_conn, jolpica_payload):
    from conftest import wrap_transport

    requests = []

    races_data = jolpica_payload("races")
    drivers_data = jolpica_payload("driverstandings")
    constructors_data = jolpica_payload("constructorstandings")
    results_data = jolpica_payload("results")

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if "races" in path:
            return httpx.Response(200, json=races_data)
        elif "driverstandings" in path:
            return httpx.Response(200, json=drivers_data)
        elif "constructorstandings" in path:
            return httpx.Response(200, json=constructors_data)
        elif "/results" in path:
            return httpx.Response(200, json=results_data)
        return httpx.Response(404, json={"error": "unexpected path"})

    pre_season_now = _dt.datetime(2026, 1, 1, 0, 0, tzinfo=_dt.UTC)
    client = JolpicaClient(transport=wrap_transport(handler))
    store = SeasonStore(db_conn, client, now=lambda: pre_season_now)
    app = PitwallApp(config=AppConfig(season=2026), store=store, now=lambda: pre_season_now)

    async with app.run_test(size=(80, 24)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await pilot.press("r")
        await app.workers.wait_for_complete()
        await pilot.pause()

        screen = app.screen
        assert isinstance(screen, ResultsScreen)

        results_requests = [r for r in requests if "/results/" in r.url.path]
        assert len(results_requests) == 0

        detail_title = screen.query_one("#results-detail-title", Static)
        detail_status = screen.query_one("#results-detail-status", Static)
        results_table = screen.query_one("#results-table", DataTable)
        rounds_table = screen.query_one("#results-rounds-table", DataTable)

        assert detail_title.display is False
        assert results_table.display is False
        assert detail_status.display is False

        assert rounds_table.display is True
        assert rounds_table.row_count == 22
        assert rounds_table.cursor_row == 0

    await client.aclose()
