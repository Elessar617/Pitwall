import asyncio
import datetime

import httpx
from conftest import notifications
from textual.widgets import DataTable, Static

from pitwall.api.jolpica import JolpicaClient
from pitwall.app import PitwallApp
from pitwall.cache.store import SeasonStore
from pitwall.config import AppConfig
from pitwall.screens.profiles import ProfilesScreen


def _check_the_loading_rosters(app, screen):
    """Check the roster page while the data is loading."""
    assert screen.query_one("#profiles-status", Static).display is False
    assert screen.query_one("#profiles-drivers-title", Static).display is True
    assert screen.query_one("#profiles-constructors-title", Static).display is True

    drivers_status = screen.query_one("#profiles-drivers-status", Static)
    assert drivers_status.display is True
    assert str(drivers_status.content) == "Loading drivers…"

    constructors_status = screen.query_one("#profiles-constructors-status", Static)
    assert constructors_status.display is True
    assert str(constructors_status.content) == "Loading constructors…"

    assert screen.query_one("#profiles-drivers-table", DataTable).display is False
    assert screen.query_one("#profiles-constructors-table", DataTable).display is False


async def test_roster_loading_state_and_chassis_isolation(db_conn, jolpica_payload):
    from conftest import FIXED_NOW, _season_payloads, wrap_transport

    gate = asyncio.Event()
    requests = []
    payloads = _season_payloads(jolpica_payload)

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if "/drivers/" in path or "/constructors/" in path:
            await gate.wait()
        for key, payload in payloads.items():
            if key in path:
                return httpx.Response(200, json=payload)
        return httpx.Response(404, json={"error": "not found"})

    transport = wrap_transport(handler)
    client = JolpicaClient(transport=transport)
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)
    app = PitwallApp(config=AppConfig(season=2026), store=store)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()

            await pilot.press("p")
            await pilot.pause()

            screen = app.screen
            assert isinstance(screen, ProfilesScreen)

            _check_the_loading_rosters(app, screen)

            assert app.sub_title == "season 2026 · data as of 14:30 UTC"

            gate.set()
            await app.workers.wait_for_complete()
            await pilot.pause()

            assert screen.query_one("#profiles-drivers-status", Static).display is False
            assert screen.query_one("#profiles-constructors-status", Static).display is False

            drivers_table = screen.query_one("#profiles-drivers-table", DataTable)
            constructors_table = screen.query_one("#profiles-constructors-table", DataTable)
            assert drivers_table.display is True
            assert drivers_table.row_count == 23
            assert constructors_table.display is True
            assert constructors_table.row_count == 11
            assert app.sub_title == "season 2026 · data as of 14:30 UTC"
    finally:
        gate.set()
        await client.aclose()


async def test_drivers_fail_constructors_render(db_conn, jolpica_payload):
    from conftest import FIXED_NOW, _season_payloads, wrap_transport

    requests = []
    payloads = _season_payloads(jolpica_payload)

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if "/drivers/" in path:
            return httpx.Response(500, json={"error": "failed"})
        for key, payload in payloads.items():
            if key in path:
                return httpx.Response(200, json=payload)
        return httpx.Response(404, json={"error": "not found"})

    transport = wrap_transport(handler)
    client = JolpicaClient(transport=transport)
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)
    app = PitwallApp(config=AppConfig(season=2026), store=store)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()

            await pilot.press("p")
            await app.workers.wait_for_complete()
            await pilot.pause()

            screen = app.screen

            drivers_status = screen.query_one("#profiles-drivers-status", Static)
            assert drivers_status.display is True
            assert str(drivers_status.content) == "Drivers unavailable — fetch failed."

            assert screen.query_one("#profiles-drivers-table", DataTable).display is False

            c_table = screen.query_one("#profiles-constructors-table", DataTable)
            assert c_table.display is True
            assert c_table.row_count == 11

            assert app.focused is c_table
            assert not any(n.severity == "error" for n in notifications(app))
            assert app.sub_title == "season 2026 · data as of 14:30 UTC"
    finally:
        await client.aclose()


async def test_constructors_fail_drivers_render(db_conn, jolpica_payload):
    from conftest import FIXED_NOW, _season_payloads, wrap_transport

    requests = []
    payloads = _season_payloads(jolpica_payload)

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if "/constructors/" in path:
            return httpx.Response(500, json={"error": "failed"})
        for key, payload in payloads.items():
            if key in path:
                return httpx.Response(200, json=payload)
        return httpx.Response(404, json={"error": "not found"})

    transport = wrap_transport(handler)
    client = JolpicaClient(transport=transport)
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)
    app = PitwallApp(config=AppConfig(season=2026), store=store)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()

            await pilot.press("p")
            await app.workers.wait_for_complete()
            await pilot.pause()

            screen = app.screen

            d_table = screen.query_one("#profiles-drivers-table", DataTable)
            assert d_table.display is True
            assert d_table.row_count == 23
            assert app.focused is d_table

            c_status = screen.query_one("#profiles-constructors-status", Static)
            assert c_status.display is True
            assert str(c_status.content) == "Constructors unavailable — fetch failed."

            assert screen.query_one("#profiles-constructors-table", DataTable).display is False
            assert not any(n.severity == "error" for n in notifications(app))
    finally:
        await client.aclose()


async def test_empty_rosters(make_fixture_transport, db_conn):
    from conftest import FIXED_NOW

    requests = []
    overrides = {
        "/drivers/": {"MRData": {"total": "0", "DriverTable": {"Drivers": []}}},
        "/constructors/": {"MRData": {"total": "0", "ConstructorTable": {"Constructors": []}}},
    }
    transport = make_fixture_transport(requests, overrides)
    client = JolpicaClient(transport=transport)
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)
    app = PitwallApp(config=AppConfig(season=2026), store=store)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()

            await pilot.press("p")
            await app.workers.wait_for_complete()
            await pilot.pause()

            screen = app.screen

            drivers_status = screen.query_one("#profiles-drivers-status", Static)
            assert drivers_status.display is True
            assert str(drivers_status.content) == "No drivers listed for season 2026."

            constructors_status = screen.query_one("#profiles-constructors-status", Static)
            assert constructors_status.display is True
            assert str(constructors_status.content) == "No constructors listed for season 2026."

            assert screen.query_one("#profiles-drivers-table", DataTable).display is False
            assert screen.query_one("#profiles-constructors-table", DataTable).display is False
            assert screen.query_one("#profiles-drivers-title", Static).display is True
            assert screen.query_one("#profiles-constructors-title", Static).display is True
    finally:
        await client.aclose()


def _seed_stale_rosters(db_conn, jolpica_payload):
    """Seed the cache with rosters that are older than the stale limit."""
    from pitwall.cache.db import (
        set_refresh_log,
        upsert_constructor_standings,
        upsert_constructors,
        upsert_driver_standings,
        upsert_drivers,
        upsert_races,
    )
    from pitwall.models import (
        parse_constructor_standings,
        parse_constructors,
        parse_driver_standings,
        parse_drivers,
        parse_races,
    )

    old_fetched = datetime.datetime(2026, 6, 7, 8, 0, tzinfo=datetime.UTC)

    races = parse_races(jolpica_payload("races"))
    upsert_races(db_conn, races, season=2026)
    set_refresh_log(db_conn, "schedule:2026", old_fetched, record_count=len(races))

    drivers_std = parse_driver_standings(jolpica_payload("driverstandings"))
    upsert_driver_standings(db_conn, 2026, drivers_std)
    set_refresh_log(db_conn, "driver_standings:2026", old_fetched, record_count=len(drivers_std))

    constructors_std = parse_constructor_standings(jolpica_payload("constructorstandings"))
    upsert_constructor_standings(db_conn, 2026, constructors_std)
    set_refresh_log(db_conn, "constructor_standings:2026", old_fetched, record_count=len(constructors_std))

    drivers = parse_drivers(jolpica_payload("drivers"))
    upsert_drivers(db_conn, drivers, season=2026)
    set_refresh_log(db_conn, "drivers:2026", old_fetched, record_count=len(drivers))

    constructors = parse_constructors(jolpica_payload("constructors"))
    upsert_constructors(db_conn, constructors, season=2026)
    set_refresh_log(db_conn, "constructors:2026", old_fetched, record_count=len(constructors))


def _check_the_stale_rosters_notices(app):
    """Check the first stale-roster page and its two notices."""
    screen = app.screen
    drivers_table = screen.query_one("#profiles-drivers-table", DataTable)
    constructors_table = screen.query_one("#profiles-constructors-table", DataTable)

    assert drivers_table.row_count == 23
    assert constructors_table.row_count == 11

    assert screen.query_one("#profiles-drivers-status", Static).display is False
    assert screen.query_one("#profiles-constructors-status", Static).display is False

    assert app.sub_title == "season 2026 · data as of 08:00 UTC · stale"

    warning_drivers_msgs = [
        n
        for n in notifications(app)
        if n.severity == "warning" and "Serving stale cached drivers (as of 08:00 UTC)." in n.message
    ]
    warning_constructors_msgs = [
        n
        for n in notifications(app)
        if n.severity == "warning" and "Serving stale cached constructors (as of 08:00 UTC)." in n.message
    ]
    assert len(warning_drivers_msgs) == 1
    assert len(warning_constructors_msgs) == 1


async def test_stale_rosters_notify_once(db_conn, jolpica_payload, make_failing_transport):
    from conftest import FIXED_NOW

    _seed_stale_rosters(db_conn, jolpica_payload)

    requests = []
    transport = make_failing_transport(requests)
    client = JolpicaClient(transport=transport)
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)
    app = PitwallApp(config=AppConfig(season=2026), store=store)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()

            await pilot.press("p")
            await app.workers.wait_for_complete()
            await pilot.pause()

            _check_the_stale_rosters_notices(app)

            await pilot.press("s")
            await pilot.pause()
            await pilot.press("p")
            await app.workers.wait_for_complete()
            await pilot.pause()

            warning_drivers_msgs_2 = [
                n
                for n in notifications(app)
                if n.severity == "warning" and "Serving stale cached drivers (as of 08:00 UTC)." in n.message
            ]
            warning_constructors_msgs_2 = [
                n
                for n in notifications(app)
                if n.severity == "warning" and "Serving stale cached constructors (as of 08:00 UTC)." in n.message
            ]
            assert len(warning_drivers_msgs_2) == 1
            assert len(warning_constructors_msgs_2) == 1
    finally:
        await client.aclose()


async def test_renders_with_empty_schedule(make_fixture_transport, db_conn):
    from conftest import FIXED_NOW

    requests = []
    overrides = {"races": {"MRData": {"total": "0", "RaceTable": {"Races": []}}}}
    transport = make_fixture_transport(requests, overrides)
    client = JolpicaClient(transport=transport)
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)
    app = PitwallApp(config=AppConfig(season=2026), store=store)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()

            await pilot.press("p")
            await app.workers.wait_for_complete()
            await pilot.pause()

            screen = app.screen
            assert screen.query_one("#profiles-drivers-table", DataTable).row_count == 23
            assert screen.query_one("#profiles-constructors-table", DataTable).row_count == 11
    finally:
        await client.aclose()
