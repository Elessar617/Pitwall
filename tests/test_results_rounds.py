import asyncio
import datetime as _dt

import httpx
from conftest import FIXED_NOW, SEASON, notifications
from textual.widgets import DataTable, Static

from pitwall.api.jolpica import JolpicaClient
from pitwall.app import PitwallApp
from pitwall.cache.store import SeasonStore
from pitwall.config import AppConfig
from pitwall.screens.results import (
    ResultsScreen,
)

# ---- SPEC-05 cycle 2 RED part B: extended tests (AC-8, AC-9, AC-10, AC-11, AC-13) ----


def _seed_stale(db_conn, jolpica_payload):
    from pitwall.cache.db import (
        set_refresh_log,
        upsert_constructor_standings,
        upsert_driver_standings,
        upsert_race_results,
        upsert_races,
    )
    from pitwall.models import (
        parse_constructor_standings,
        parse_driver_standings,
        parse_races,
        parse_results,
    )

    old_fetched = _dt.datetime(2026, 6, 7, 8, 0, tzinfo=_dt.UTC)
    races = parse_races(jolpica_payload("races"))
    upsert_races(db_conn, races, season=SEASON)
    set_refresh_log(db_conn, f"schedule:{SEASON}", old_fetched, record_count=len(races))

    drivers = parse_driver_standings(jolpica_payload("driverstandings"))
    upsert_driver_standings(db_conn, SEASON, drivers)
    set_refresh_log(db_conn, f"driver_standings:{SEASON}", old_fetched, record_count=len(drivers))

    constructors = parse_constructor_standings(jolpica_payload("constructorstandings"))
    upsert_constructor_standings(db_conn, SEASON, constructors)
    set_refresh_log(db_conn, f"constructor_standings:{SEASON}", old_fetched, record_count=len(constructors))

    results = parse_results(jolpica_payload("results"))
    upsert_race_results(db_conn, season=SEASON, round=6, results=results)
    set_refresh_log(db_conn, f"results:{SEASON}:6", old_fetched, record_count=len(results))


async def _check_round_6_again_from_cache(pilot, app, requests, results_table, rounds_table):
    """Press up and check that round 6 comes back from the cache."""
    # Press up (back to round 6)
    await pilot.press("up")
    await app.workers.wait_for_complete()
    await pilot.pause()

    assert rounds_table.cursor_row == 5

    r6_requests_after = [r for r in requests if "/2026/6/results" in r.url.path]
    assert len(r6_requests_after) == 1  # cache reuse

    assert results_table.display is True
    assert results_table.row_count == 22


async def _check_round_7_is_empty(pilot, app, requests, rounds_table, detail_title, detail_status, results_table):
    """Press down and check the empty round 7."""
    # Press down (rounds table focused, cursor 5 -> 6)
    await pilot.press("down")
    await app.workers.wait_for_complete()
    await pilot.pause()

    assert rounds_table.cursor_row == 6

    r7_requests = [r for r in requests if "/2026/7/results" in r.url.path]
    assert len(r7_requests) == 1

    # 'Round 7 — Barcelona Grand Prix' title
    assert detail_title.display is True
    assert str(detail_title.content) == "Round 7 — Barcelona Grand Prix"

    # 'No results available for round 7.' status
    assert detail_status.display is True
    assert str(detail_status.content) == "No results available for round 7."
    assert results_table.display is False


async def test_round_switching_empty_and_cache_reuse(db_conn, jolpica_payload):
    from conftest import wrap_transport

    requests = []

    races_data = jolpica_payload("races")
    drivers_data = jolpica_payload("driverstandings")
    constructors_data = jolpica_payload("constructorstandings")
    results_data = jolpica_payload("results")
    empty_results = {"MRData": {"total": "0", "RaceTable": {"Races": []}}}

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if "races" in path:
            return httpx.Response(200, json=races_data)
        elif "driverstandings" in path:
            return httpx.Response(200, json=drivers_data)
        elif "constructorstandings" in path:
            return httpx.Response(200, json=constructors_data)
        elif "/2026/6/results" in path:
            return httpx.Response(200, json=results_data)
        elif "/2026/7/results" in path:
            return httpx.Response(200, json=empty_results)
        return httpx.Response(404, json={"error": "unexpected path"})

    client = JolpicaClient(transport=wrap_transport(handler))
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)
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
        rounds_table = screen.query_one("#results-rounds-table", DataTable)

        assert rounds_table.cursor_row == 5

        # Exact request-path counts
        r6_requests = [r for r in requests if "/2026/6/results" in r.url.path]
        assert len(r6_requests) == 1

        await _check_round_7_is_empty(pilot, app, requests, rounds_table, detail_title, detail_status, results_table)

        await _check_round_6_again_from_cache(pilot, app, requests, results_table, rounds_table)

    await client.aclose()


def _check_the_loading_state(app, detail_title, detail_status, results_table, rounds_table):
    """Check the screen while the round results are still loading."""
    # 'Loading results for round 6…'
    assert detail_status.display is True
    assert str(detail_status.content) == "Loading results for round 6…"
    assert results_table.display is False

    # rounds table focused
    assert rounds_table.display is True
    assert app.focused is rounds_table

    # subtitle untouched by round fetches
    assert app.sub_title == "season 2026 · data as of 14:30 UTC"
    assert detail_title.display is True
    assert str(detail_title.content) == "Round 6 — Monaco Grand Prix"


async def test_round_loading_state_and_chassis_isolation(db_conn, jolpica_payload):
    from conftest import wrap_transport

    requests = []
    gate = asyncio.Event()

    races_data = jolpica_payload("races")
    drivers_data = jolpica_payload("driverstandings")
    constructors_data = jolpica_payload("constructorstandings")
    results_data = jolpica_payload("results")

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if "races" in path:
            return httpx.Response(200, json=races_data)
        elif "driverstandings" in path:
            return httpx.Response(200, json=drivers_data)
        elif "constructorstandings" in path:
            return httpx.Response(200, json=constructors_data)
        elif "/2026/6/results" in path:
            await gate.wait()
            return httpx.Response(200, json=results_data)
        return httpx.Response(404, json={"error": "unexpected path"})

    client = JolpicaClient(transport=wrap_transport(handler))
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)
    app = PitwallApp(config=AppConfig(season=2026), store=store, now=lambda: FIXED_NOW)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()

            await pilot.press("r")
            await pilot.pause()

            screen = app.screen
            assert isinstance(screen, ResultsScreen)

            detail_title = screen.query_one("#results-detail-title", Static)
            detail_status = screen.query_one("#results-detail-status", Static)
            results_table = screen.query_one("#results-table", DataTable)
            rounds_table = screen.query_one("#results-rounds-table", DataTable)

            _check_the_loading_state(app, detail_title, detail_status, results_table, rounds_table)

            gate.set()
            await app.workers.wait_for_complete()
            await pilot.pause()

            assert detail_status.display is False
            assert results_table.display is True
            assert results_table.row_count == 22
    finally:
        gate.set()
        await client.aclose()


async def test_round_fetch_error_state(db_conn, jolpica_payload):
    from conftest import wrap_transport

    requests = []

    races_data = jolpica_payload("races")
    drivers_data = jolpica_payload("driverstandings")
    constructors_data = jolpica_payload("constructorstandings")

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
            return httpx.Response(500, json={"error": "failed"})
        return httpx.Response(404, json={"error": "unexpected path"})

    client = JolpicaClient(transport=wrap_transport(handler))
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)
    app = PitwallApp(config=AppConfig(season=2026), store=store, now=lambda: FIXED_NOW)

    async with app.run_test(size=(80, 24)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await pilot.press("r")
        await app.workers.wait_for_complete()
        await pilot.pause()

        screen = app.screen
        assert isinstance(screen, ResultsScreen)

        detail_status = screen.query_one("#results-detail-status", Static)
        results_table = screen.query_one("#results-table", DataTable)
        rounds_table = screen.query_one("#results-rounds-table", DataTable)

        # 'Results unavailable — fetch failed for round 6.'
        assert detail_status.display is True
        assert str(detail_status.content) == "Results unavailable — fetch failed for round 6."
        assert results_table.display is False

        assert rounds_table.display is True
        assert app.focused is rounds_table
        assert app.screen is screen

        # subtitle unchanged
        assert app.sub_title == "season 2026 · data as of 14:30 UTC"

        # no new notifications
        assert len(notifications(app)) == 0

    await client.aclose()


async def test_stale_round_results_notify(db_conn, jolpica_payload, make_failing_transport):
    _seed_stale(db_conn, jolpica_payload)
    requests = []

    client = JolpicaClient(transport=make_failing_transport(requests))
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)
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
        detail_status = screen.query_one("#results-detail-status", Static)

        # both tables render
        assert rounds_table.row_count == 22
        assert results_table.row_count == 22
        assert detail_status.display is False

        # subtitle stale
        assert app.sub_title == "season 2026 · data as of 08:00 UTC · stale"

        # warning notification containing 'Serving stale cached results for round 6 (as of 08:00 UTC).'
        assert len(notifications(app)) > 0
        warning_notifs = [
            n
            for n in notifications(app)
            if n.severity == "warning" and "Serving stale cached results for round 6 (as of 08:00 UTC)." in n.message
        ]
        assert len(warning_notifs) == 1

    await client.aclose()
