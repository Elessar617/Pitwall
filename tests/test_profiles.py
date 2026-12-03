import asyncio

from textual.widgets import DataTable, Static

from pitwall.api.jolpica import JolpicaClient
from pitwall.app import PitwallApp
from pitwall.cache.store import SeasonStore
from pitwall.config import AppConfig
from pitwall.screens.cells import EM_DASH
from pitwall.screens.profiles import ProfilesScreen
from pitwall.screens.schedule import ScheduleScreen
from pitwall.screens.standings import StandingsScreen


def _check_the_driver_cells(drivers_table):
    """Check the literal cells of the drivers table."""
    # literal cell checks:
    # row 0 = 23, Alexander Albon, ALB, Thai, 1996-03-23
    assert [str(c) for c in drivers_table.get_row_at(0)] == ["23", "Alexander Albon", "ALB", "Thai", "1996-03-23"]
    # row 1 = 14, Fernando Alonso, ALO, Spanish, 1981-07-29
    assert [str(c) for c in drivers_table.get_row_at(1)] == [
        "14",
        "Fernando Alonso",
        "ALO",
        "Spanish",
        "1981-07-29",
    ]
    # row 7 = —, Jak Crawford, —, —, —
    assert [str(c) for c in drivers_table.get_row_at(7)] == [EM_DASH, "Jak Crawford", EM_DASH, EM_DASH, EM_DASH]
    # row 11 = 27, Nico Hülkenberg, HUL, German, 1987-08-19
    assert [str(c) for c in drivers_table.get_row_at(11)] == [
        "27",
        "Nico Hülkenberg",
        "HUL",
        "German",
        "1987-08-19",
    ]
    # row 17 = 81, Oscar Piastri, PIA, Australian, 2001-04-06
    assert [str(c) for c in drivers_table.get_row_at(17)] == [
        "81",
        "Oscar Piastri",
        "PIA",
        "Australian",
        "2001-04-06",
    ]
    # row 18 = 11, Sergio Pérez, PER, Mexican, 1990-01-26
    assert [str(c) for c in drivers_table.get_row_at(18)] == ["11", "Sergio Pérez", "PER", "Mexican", "1990-01-26"]
    # row 22 = 3, Max Verstappen, VER, Dutch, 1997-09-30
    assert [str(c) for c in drivers_table.get_row_at(22)] == ["3", "Max Verstappen", "VER", "Dutch", "1997-09-30"]


async def test_loaded_drivers_section(injected_store):
    _conn, _client, store, _requests = injected_store
    app = PitwallApp(config=AppConfig(season=2026), store=store)
    async with app.run_test(size=(80, 24)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await pilot.press("p")
        await app.workers.wait_for_complete()
        await pilot.pause()

        screen = app.screen
        assert isinstance(screen, ProfilesScreen)

        # Drivers title and table display states
        drivers_title = screen.query_one("#profiles-drivers-title", Static)
        assert drivers_title.display is True
        assert str(drivers_title.content) == "Drivers"

        drivers_status = screen.query_one("#profiles-drivers-status", Static)
        assert drivers_status.display is False

        profiles_status = screen.query_one("#profiles-status", Static)
        assert profiles_status.display is False

        drivers_table = screen.query_one("#profiles-drivers-table", DataTable)
        assert drivers_table.display is True

        labels = [str(col.label) for col in drivers_table.columns.values()]
        assert labels == ["No", "Driver", "Code", "Nationality", "Born"]
        assert drivers_table.row_count == 23

        _check_the_driver_cells(drivers_table)


async def test_loaded_constructors_section(injected_store):
    _conn, _client, store, _requests = injected_store
    app = PitwallApp(config=AppConfig(season=2026), store=store)
    async with app.run_test(size=(80, 24)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await pilot.press("p")
        await app.workers.wait_for_complete()
        await pilot.pause()

        screen = app.screen

        constructors_title = screen.query_one("#profiles-constructors-title", Static)
        assert constructors_title.display is True
        assert str(constructors_title.content) == "Constructors"

        constructors_status = screen.query_one("#profiles-constructors-status", Static)
        assert constructors_status.display is False

        constructors_table = screen.query_one("#profiles-constructors-table", DataTable)
        assert constructors_table.display is True

        labels = [str(col.label) for col in constructors_table.columns.values()]
        assert labels == ["Team", "Nationality"]
        assert constructors_table.row_count == 11

        # Row checks:
        assert [str(c) for c in constructors_table.get_row_at(0)] == ["Alpine F1 Team", "French"]
        assert [str(c) for c in constructors_table.get_row_at(1)] == ["Aston Martin", "British"]
        assert [str(c) for c in constructors_table.get_row_at(8)] == ["RB F1 Team", "Italian"]
        assert [str(c) for c in constructors_table.get_row_at(9)] == ["Red Bull", "Austrian"]
        assert [str(c) for c in constructors_table.get_row_at(10)] == ["Williams", "British"]


async def test_on_demand_request_contract(injected_store):
    _conn, _client, store, requests = injected_store
    app = PitwallApp(config=AppConfig(season=2026), store=store)
    async with app.run_test(size=(80, 24)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        # the recorder holds exactly 3 requests (no rosters)
        assert len(requests) == 3
        for req in requests:
            path = req.url.path
            assert "/drivers/" not in path
            assert "/constructors/" not in path

        # press "p"
        await pilot.press("p")
        await app.workers.wait_for_complete()
        await pilot.pause()

        # after p + wait: exactly 5 requests
        assert len(requests) == 5
        roster_reqs = [r for r in requests if "/drivers/" in r.url.path or "/constructors/" in r.url.path]
        assert len(roster_reqs) == 2
        assert roster_reqs[0].url.path == "/ergast/f1/2026/drivers/"
        assert roster_reqs[1].url.path == "/ergast/f1/2026/constructors/"

        # press "s", then "p", + wait: still exactly 5 requests
        await pilot.press("s")
        await pilot.pause()
        await pilot.press("p")
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert len(requests) == 5


async def test_season_loading_state(db_conn, jolpica_payload, make_gated_transport):
    from conftest import FIXED_NOW

    gate = asyncio.Event()
    requests = []
    transport = make_gated_transport(requests, gate)
    client = JolpicaClient(transport=transport)
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)
    app = PitwallApp(config=AppConfig(season=2026), store=store)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("p")
            await pilot.pause()

            screen = app.screen
            assert isinstance(screen, ProfilesScreen)

            status = screen.query_one("#profiles-status", Static)
            assert status.display is True
            assert str(status.content) == "Loading profiles…"

            widgets = [
                "#profiles-drivers-title",
                "#profiles-drivers-status",
                "#profiles-drivers-table",
                "#profiles-constructors-title",
                "#profiles-constructors-status",
                "#profiles-constructors-table",
            ]
            for w_id in widgets:
                widget = screen.query_one(w_id)
                assert widget.display is False

            assert app.sub_title == "season 2026 · loading…"

            gate.set()
            await app.workers.wait_for_complete()
    finally:
        gate.set()
        await client.aclose()


async def test_season_error_state(db_conn, make_failing_transport):
    from conftest import FIXED_NOW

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
            await pilot.pause()

            screen = app.screen
            assert isinstance(screen, ProfilesScreen)

            status = screen.query_one("#profiles-status", Static)
            assert status.display is True
            assert str(status.content) == "Profiles unavailable — season load failed."

            widgets = [
                "#profiles-drivers-title",
                "#profiles-drivers-status",
                "#profiles-drivers-table",
                "#profiles-constructors-title",
                "#profiles-constructors-status",
                "#profiles-constructors-table",
            ]
            for w_id in widgets:
                widget = screen.query_one(w_id)
                assert widget.display is False

            for req in requests:
                path = req.url.path
                assert "/drivers/" not in path
                assert "/constructors/" not in path

            assert app.screen is screen
            assert app.sub_title == "season 2026 · load failed"
    finally:
        await client.aclose()


async def test_focus_and_nav_keys(injected_store):
    _conn, _client, store, requests = injected_store
    app = PitwallApp(config=AppConfig(season=2026), store=store)
    async with app.run_test(size=(80, 24)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()

        await pilot.press("p")
        await app.workers.wait_for_complete()
        await pilot.pause()

        drivers_table = app.screen.query_one("#profiles-drivers-table", DataTable)
        constructors_table = app.screen.query_one("#profiles-constructors-table", DataTable)
        assert app.focused is drivers_table

        await pilot.press("p")
        await pilot.pause()
        assert isinstance(app.screen, ProfilesScreen)

        await pilot.press("tab")
        await pilot.pause()
        assert app.focused is constructors_table

        assert constructors_table.cursor_row == 0
        await pilot.press("down")
        await pilot.pause()
        assert constructors_table.cursor_row == 1

        await pilot.press("shift+tab")
        await pilot.pause()
        assert app.focused is drivers_table

        assert drivers_table.cursor_row == 0
        await pilot.press("down")
        await pilot.pause()
        assert drivers_table.cursor_row == 1

        assert len(requests) == 5

        await pilot.press("n")
        await pilot.pause()
        assert isinstance(app.screen, StandingsScreen)

        await pilot.press("p")
        await pilot.pause()
        assert isinstance(app.screen, ProfilesScreen)
        assert app.screen.query_one("#profiles-drivers-table", DataTable).row_count == 23
        assert app.screen.query_one("#profiles-constructors-table", DataTable).row_count == 11
        assert len(requests) == 5

        await pilot.press("s")
        await pilot.pause()
        assert isinstance(app.screen, ScheduleScreen)

        await pilot.press("p")
        await pilot.pause()
        assert isinstance(app.screen, ProfilesScreen)

        await pilot.press("q")
        await pilot.pause()


async def test_midload_wander_away(db_conn, make_gated_transport):
    from conftest import FIXED_NOW

    gate = asyncio.Event()
    requests = []
    transport = make_gated_transport(requests, gate)
    client = JolpicaClient(transport=transport)
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)
    app = PitwallApp(config=AppConfig(season=2026), store=store)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            # (e) press p during load (season-loading state)
            await pilot.press("p")
            await pilot.pause()

            screen = app.screen
            assert isinstance(screen, ProfilesScreen)
            status = screen.query_one("#profiles-status", Static)
            assert status.display is True
            assert str(status.content) == "Loading profiles…"

            # press s (back to schedule)
            await pilot.press("s")
            await pilot.pause()
            assert isinstance(app.screen, ScheduleScreen)

            # open the gate, await completion
            gate.set()
            await app.workers.wait_for_complete()
            await pilot.pause()

            # app.focused is the schedule screen's #schedule-table (inactive profiles screen did not steal focus)
            schedule_table = app.screen.query_one("#schedule-table", DataTable)
            assert app.focused is schedule_table

            # pressing p then shows the tables populated
            await pilot.press("p")
            await pilot.pause()
            assert app.screen is screen

            assert screen.query_one("#profiles-drivers-table", DataTable).row_count == 23
            assert screen.query_one("#profiles-constructors-table", DataTable).row_count == 11
    finally:
        gate.set()
        await client.aclose()


async def test_load_completes_on_profiles_screen(db_conn, make_gated_transport):
    from conftest import FIXED_NOW

    gate = asyncio.Event()
    requests = []
    transport = make_gated_transport(requests, gate)
    client = JolpicaClient(transport=transport)
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)
    app = PitwallApp(config=AppConfig(season=2026), store=store)

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            # (f) press p during load and stay
            await pilot.press("p")
            await pilot.pause()

            screen = app.screen
            assert isinstance(screen, ProfilesScreen)
            status = screen.query_one("#profiles-status", Static)
            assert status.display is True
            assert str(status.content) == "Loading profiles…"

            # open the gate, await completion
            gate.set()
            await app.workers.wait_for_complete()
            await pilot.pause()

            # app.focused is #profiles-drivers-table
            drivers_table = screen.query_one("#profiles-drivers-table", DataTable)
            assert app.focused is drivers_table
    finally:
        gate.set()
        await client.aclose()
