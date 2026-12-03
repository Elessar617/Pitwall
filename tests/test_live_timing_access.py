import asyncio

import pytest
from conftest import notifications
from live_screen_fakes import OpenF1Server, SleepGate, build_app, open_live, wait_until
from textual.widgets import DataTable, Static

from pitwall.app import PitwallApp
from pitwall.config import AppConfig
from pitwall.openf1.auth import OpenF1Credentials
from pitwall.openf1.pacer import RequestPacer

CREDS = OpenF1Credentials(username="me", password="pw-SECRET-1")  # noqa: S106 - made-up test value
ANON = (
    "Live unavailable — OpenF1 refused access (HTTP {n}). "
    "Live data needs an OpenF1 subscription: set OPENF1_USERNAME and OPENF1_PASSWORD."
)
AUTH = "Live unavailable — OpenF1 refused access (HTTP {n}). Check that the account has an OpenF1 subscription."
LOGIN_HINT = "Live unavailable — OpenF1 login failed (HTTP {n}). Check OPENF1_USERNAME and OPENF1_PASSWORD."
LOGIN_PLAIN = "Live unavailable — OpenF1 login failed (HTTP {n})."


def widgets(app):
    status = app.screen.query_one("#live-status", Static)
    table = app.screen.query_one("#live-table", DataTable)
    map_widget = app.screen.query_one("#live-map", Static)
    return str(status.content), table, map_widget


def errors_of(app):
    return [(n.message, n.severity) for n in notifications(app)]


def test_app_stores_the_three_openf1_seams():
    pacer = RequestPacer()

    async def sleeper(_s: float) -> None:
        return None

    app = PitwallApp(AppConfig(season=2026), openf1_credentials=CREDS, openf1_sleep=sleeper, openf1_pacer=pacer)

    assert app.openf1_credentials is CREDS
    assert app.openf1_sleep is sleeper
    assert app.openf1_pacer is pacer


def test_app_defaults_to_no_login_a_real_sleep_and_its_own_pacer():
    first = PitwallApp(AppConfig(season=2026))
    second = PitwallApp(AppConfig(season=2026))

    assert first.openf1_credentials is None
    assert first.openf1_sleep is asyncio.sleep
    assert isinstance(first.openf1_pacer, RequestPacer)
    assert first.openf1_pacer is not second.openf1_pacer


async def test_screen_builds_its_client_with_the_login_and_the_app_pacer(injected_store, excerpt_dir):
    _conn, _client, store, _requests = injected_store
    server = OpenF1Server(excerpt_dir)
    gate = SleepGate()
    app = build_app(store, server, gate, creds=CREDS)
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await open_live(app, pilot)
            await wait_until(pilot, lambda: len(gate.history) >= 1, "first poll sleep")
            assert server.requests[0].method == "POST"
            assert str(server.requests[0].url) == "https://api.openf1.org/token"
            assert server.requests[1].headers["authorization"] == "Bearer tok-SECRET-2"
            assert len(app.openf1_pacer.history) == 2
    finally:
        gate.release(10)


@pytest.mark.parametrize("status", [401, 403])
async def test_discovery_refused_without_a_login_says_so_and_notifies_once(injected_store, excerpt_dir, status):
    _conn, _client, store, _requests = injected_store
    server = OpenF1Server(excerpt_dir)
    server.sessions_statuses = [status]
    app = build_app(store, server, SleepGate())
    async with app.run_test(size=(120, 40)) as pilot:
        await open_live(app, pilot)
        await app.screen.workers.wait_for_complete()
        await pilot.pause()
        text, table, map_widget = widgets(app)

        assert text == ANON.format(n=status)
        assert table.display is False
        assert map_widget.display is False
        assert errors_of(app) == [(f"OpenF1 refused access (HTTP {status})", "error")]
        assert server.posts == []


async def test_discovery_401_with_a_login_renews_once_then_says_check_the_account(injected_store, excerpt_dir):
    _conn, _client, store, _requests = injected_store
    server = OpenF1Server(excerpt_dir)
    server.sessions_statuses = [401]
    app = build_app(store, server, SleepGate(), creds=CREDS)
    async with app.run_test(size=(120, 40)) as pilot:
        await open_live(app, pilot)
        await app.screen.workers.wait_for_complete()
        await pilot.pause()
        text, _table, _map = widgets(app)

        assert text == AUTH.format(n=401)
        assert [r.method for r in server.requests] == ["POST", "GET", "POST", "GET"]
        assert errors_of(app) == [("OpenF1 refused access (HTTP 401)", "error")]


async def test_discovery_403_with_a_login_sends_no_second_post(injected_store, excerpt_dir):
    _conn, _client, store, _requests = injected_store
    server = OpenF1Server(excerpt_dir)
    server.sessions_statuses = [403]
    app = build_app(store, server, SleepGate(), creds=CREDS)
    async with app.run_test(size=(120, 40)) as pilot:
        await open_live(app, pilot)
        await app.screen.workers.wait_for_complete()
        await pilot.pause()
        text, _table, _map = widgets(app)

        assert text == AUTH.format(n=403)
        assert [r.method for r in server.requests] == ["POST", "GET"]


@pytest.mark.parametrize("status", [429, 500])
async def test_discovery_429_or_5xx_still_says_could_not_reach_openf1(injected_store, excerpt_dir, status):
    _conn, _client, store, _requests = injected_store
    server = OpenF1Server(excerpt_dir)
    server.sessions_statuses = [status]
    app = build_app(store, server, SleepGate())
    async with app.run_test(size=(120, 40)) as pilot:
        await open_live(app, pilot)
        await app.screen.workers.wait_for_complete()
        await pilot.pause()
        text, _table, _map = widgets(app)

        assert text == "Live unavailable — could not reach OpenF1."


async def test_discovery_network_error_still_says_could_not_reach_openf1(injected_store, excerpt_dir):
    _conn, _client, store, _requests = injected_store
    server = OpenF1Server(excerpt_dir)
    server.network_error_on = "sessions"
    app = build_app(store, server, SleepGate())
    async with app.run_test(size=(120, 40)) as pilot:
        await open_live(app, pilot)
        await app.screen.workers.wait_for_complete()
        await pilot.pause()
        text, _table, _map = widgets(app)

        assert text == "Live unavailable — could not reach OpenF1."


@pytest.mark.parametrize("status", [400, 401, 403, 422])
async def test_a_rejected_login_at_discovery_asks_to_check_the_variables(injected_store, excerpt_dir, status):
    _conn, _client, store, _requests = injected_store
    server = OpenF1Server(excerpt_dir)
    server.token_statuses = [status]
    app = build_app(store, server, SleepGate(), creds=CREDS)
    async with app.run_test(size=(120, 40)) as pilot:
        await open_live(app, pilot)
        await app.screen.workers.wait_for_complete()
        await pilot.pause()
        text, table, map_widget = widgets(app)

        assert text == LOGIN_HINT.format(n=status)
        assert table.display is False
        assert map_widget.display is False
        assert errors_of(app) == [(f"OpenF1 login failed (HTTP {status})", "error")]
        assert [r.method for r in server.requests] == ["POST"]


@pytest.mark.parametrize("status", [429, 500, -200])
async def test_another_login_failure_at_discovery_has_no_hint(injected_store, excerpt_dir, status):
    _conn, _client, store, _requests = injected_store
    server = OpenF1Server(excerpt_dir)
    server.token_statuses = [status]
    app = build_app(store, server, SleepGate(), creds=CREDS)
    async with app.run_test(size=(120, 40)) as pilot:
        await open_live(app, pilot)
        await app.screen.workers.wait_for_complete()
        await pilot.pause()
        text, _table, _map = widgets(app)
        shown = 200 if status == -200 else status

        assert text == LOGIN_PLAIN.format(n=shown)
        assert errors_of(app) == [(f"OpenF1 login failed (HTTP {shown})", "error")]
        assert [r.method for r in server.requests] == ["POST"]


async def test_a_refused_first_tick_stops_the_loop_with_the_stop_status(injected_store, excerpt_dir):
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
            text, _table, _map = widgets(app)
            sent = len(server.requests)
            gate.release(3)
            await pilot.pause()

            assert text == "Live stopped — OpenF1 refused access (HTTP 403)."
            assert "retrying" not in text
            assert len(server.requests) == sent
            assert errors_of(app) == []
    finally:
        gate.release(10)


async def test_a_refusal_after_data_keeps_the_table_and_map_as_they_were(injected_store, excerpt_dir):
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
            _text, table, map_widget = widgets(app)
            rows, table_shown, map_shown = table.row_count, table.display, map_widget.display
            assert rows == 22
            server.data_status = 401
            gate.release()
            await app.screen.workers.wait_for_complete()
            await pilot.pause()
            text, table, map_widget = widgets(app)

            assert text == "Live stopped — OpenF1 refused access (HTTP 401)."
            assert (table.row_count, table.display, map_widget.display) == (rows, table_shown, map_shown)
    finally:
        gate.release(10)


async def test_a_rejected_login_during_a_tick_stops_the_loop_with_the_login_text(injected_store, excerpt_dir):
    _conn, _client, store, _requests = injected_store
    server = OpenF1Server(excerpt_dir)
    server.token_statuses = [200, 401]
    server.data_status = 401
    gate = SleepGate()
    app = build_app(store, server, gate, creds=CREDS)
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await open_live(app, pilot)
            await wait_until(pilot, lambda: len(gate.history) >= 1, "first poll sleep")
            gate.release()
            await app.screen.workers.wait_for_complete()
            await pilot.pause()
            text, _table, _map = widgets(app)

            assert text == "Live stopped — OpenF1 login failed (HTTP 401)."
    finally:
        gate.release(10)


async def test_a_login_failure_that_is_not_a_rejection_keeps_retrying(injected_store, excerpt_dir):
    _conn, _client, store, _requests = injected_store
    server = OpenF1Server(excerpt_dir)
    server.token_statuses = [200, 500]
    server.data_status = 401
    gate = SleepGate()
    app = build_app(store, server, gate, creds=CREDS)
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await open_live(app, pilot)
            await wait_until(pilot, lambda: len(gate.history) >= 1, "first poll sleep")
            gate.release()
            await wait_until(pilot, lambda: len(gate.history) >= 2, "second poll sleep")
            text, _table, _map = widgets(app)

            assert text == "Live: Race — waiting for data… · retrying (1)"
    finally:
        gate.release(10)


async def test_a_partial_failure_still_shows_retrying(injected_store, excerpt_dir):
    _conn, _client, store, _requests = injected_store
    server = OpenF1Server(excerpt_dir)
    server.network_error_on = "location"
    gate = SleepGate()
    app = build_app(store, server, gate)
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await open_live(app, pilot)
            await wait_until(pilot, lambda: len(gate.history) >= 1, "first poll sleep")
            gate.release()
            await wait_until(pilot, lambda: len(gate.history) >= 2, "second poll sleep")
            text, _table, _map = widgets(app)

            assert text.startswith("Live · data to ")
            assert text.endswith(" UTC · retrying (1)")
    finally:
        gate.release(10)


async def test_table_shows_after_the_driver_list_arrives_late(injected_store, excerpt_dir):
    _conn, _client, store, _requests = injected_store
    server = OpenF1Server(excerpt_dir)
    server.empty_drivers_calls = 2
    gate = SleepGate()
    app = build_app(store, server, gate)
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await open_live(app, pilot)
            await wait_until(pilot, lambda: len(gate.history) >= 1, "first poll sleep")
            gate.release()
            await wait_until(pilot, lambda: len(gate.history) >= 2, "second poll sleep")
            _text, table, _map = widgets(app)
            assert table.display is False
            gate.release()
            await wait_until(pilot, lambda: len(gate.history) >= 3, "third poll sleep")
            _text, table, _map = widgets(app)
            assert table.display is False
            gate.release()
            await wait_until(pilot, lambda: len(gate.history) >= 4, "fourth poll sleep")
            _text, table, _map = widgets(app)

            assert table.display is True
            assert table.row_count == 1
            assert server.drivers_calls == 3
    finally:
        gate.release(10)
