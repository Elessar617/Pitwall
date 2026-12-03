"""Behavior tests for the live OpenF1 screen states: connecting, errors, no session, waiting, lag and retries."""

import asyncio
from datetime import UTC, datetime

import httpx
import pytest
from conftest import no_wait, notifications, wrap_transport
from live_timing_fakes import SleepGate, build_live_handler
from textual.widgets import DataTable, Static

from pitwall.app import PitwallApp
from pitwall.config import AppConfig


@pytest.mark.asyncio
async def test_live_connecting_gated(injected_store, excerpt_dir):
    """AC-9d: Discovery-gated variant displays 'Connecting to live session…'."""
    _conn, _client, store, _requests = injected_store
    gate = SleepGate()
    recorded_requests = []
    sessions_gate = asyncio.Event()

    handler = build_live_handler(excerpt_dir, recorded_requests, sessions_gate=sessions_gate)
    transport = wrap_transport(handler)

    test_clock = datetime(2026, 5, 24, 20, 33, 0, tzinfo=UTC)

    app = PitwallApp(
        config=AppConfig(season=2026, live=True),
        store=store,
        replay_sleep=gate.sleep,
        now=lambda: test_clock,
    )
    app.openf1_transport, app.openf1_sleep = transport, no_wait

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()

            await pilot.press("l")
            await pilot.pause()

            # The worker is held at sessions discovery request, status should be Connecting
            status_widget = app.screen.query_one("#live-status", Static)
            assert str(status_widget.content) == "Connecting to live session…"

            # Let discovery complete
            sessions_gate.set()

            # Wait for first sleep to be reached
            for _ in range(100):
                if len(gate.history) >= 1:
                    break
                await pilot.pause()
    finally:
        for _ in range(10):
            gate.release()


@pytest.mark.asyncio
async def test_live_discovery_error(injected_store):
    """AC-10a: Discovery transport error -> Live unavailable and notification."""
    _conn, _client, store, _requests = injected_store

    async def error_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection failed")  # noqa: TRY003 - the fake transport copies the text of a real connect failure

    transport = wrap_transport(error_handler)
    app = PitwallApp(
        config=AppConfig(season=2026, live=True),
        store=store,
    )
    app.openf1_transport, app.openf1_sleep = transport, no_wait

    async with app.run_test() as pilot:
        await app.workers.wait_for_complete()
        await pilot.press("l")
        await app.screen.workers.wait_for_complete()
        await pilot.pause()

        status_widget = app.screen.query_one("#live-status", Static)
        assert str(status_widget.content) == "Live unavailable — could not reach OpenF1."

        # exactly one error notification
        errors = [n.message for n in notifications(app) if n.severity == "error"]
        assert len(errors) == 1


@pytest.mark.asyncio
async def test_live_no_session(injected_store):
    """AC-10b: Discovery returns empty/404 -> Live unavailable — no session found."""
    _conn, _client, store, _requests = injected_store

    async def empty_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[])

    transport = wrap_transport(empty_handler)
    app = PitwallApp(
        config=AppConfig(season=2026, live=True),
        store=store,
    )
    app.openf1_transport, app.openf1_sleep = transport, no_wait

    async with app.run_test() as pilot:
        await app.workers.wait_for_complete()
        await pilot.press("l")
        await app.screen.workers.wait_for_complete()
        await pilot.pause()

        status_widget = app.screen.query_one("#live-status", Static)
        assert str(status_widget.content) == "Live unavailable — no session found."


@pytest.mark.asyncio
async def test_live_ended_session(injected_store, excerpt_dir):
    """AC-10c: Clock after date_end + 3600 -> Live unavailable — latest session ended."""
    _conn, _client, store, _requests = injected_store
    recorded_requests = []
    handler = build_live_handler(excerpt_dir, recorded_requests)
    transport = wrap_transport(handler)

    # Ended clock (2026-05-25 12:00:00 UTC)
    test_clock = datetime(2026, 5, 25, 12, 0, 0, tzinfo=UTC)

    app = PitwallApp(
        config=AppConfig(season=2026, live=True),
        store=store,
        now=lambda: test_clock,
    )
    app.openf1_transport, app.openf1_sleep = transport, no_wait

    async with app.run_test() as pilot:
        await app.workers.wait_for_complete()
        await pilot.press("l")
        await app.screen.workers.wait_for_complete()
        await pilot.pause()

        status_widget = app.screen.query_one("#live-status", Static)
        assert str(status_widget.content) == "Live unavailable — latest session (Race) ended 21:00 UTC."


@pytest.mark.asyncio
async def test_live_upcoming(injected_store, excerpt_dir):
    """AC-10d: Clock before date_start - 900 -> Live: Race has not started — begins 19:00 UTC."""
    _conn, _client, store, _requests = injected_store
    recorded_requests = []
    handler = build_live_handler(excerpt_dir, recorded_requests)
    transport = wrap_transport(handler)

    # Upcoming clock (2026-05-24 17:00:00 UTC)
    test_clock = datetime(2026, 5, 24, 17, 0, 0, tzinfo=UTC)

    app = PitwallApp(
        config=AppConfig(season=2026, live=True),
        store=store,
        now=lambda: test_clock,
    )
    app.openf1_transport, app.openf1_sleep = transport, no_wait

    async with app.run_test() as pilot:
        await app.workers.wait_for_complete()
        await pilot.press("l")
        await app.screen.workers.wait_for_complete()
        await pilot.pause()

        status_widget = app.screen.query_one("#live-status", Static)
        assert str(status_widget.content) == "Live: Race has not started — begins 19:00 UTC."


def _make_empty_streams_handler(recorded_requests):
    """Build a mock server that knows the session and answers 404 for every stream."""

    # All streams return empty/404
    async def empty_streams_handler(request: httpx.Request) -> httpx.Response:
        recorded_requests.append(request)
        url_str = str(request.url)
        if "sessions" in url_str:
            return httpx.Response(
                200,
                json=[
                    {
                        "session_key": 11291,
                        "meeting_key": 1285,
                        "session_name": "Race",
                        "session_type": "Race",
                        "date_start": "2026-05-24T19:00:00+00:00",
                        "date_end": "2026-05-24T21:00:00+00:00",
                        "circuit_short_name": "Montreal",
                    }
                ],
            )
        return httpx.Response(404, json=[])

    return empty_streams_handler


@pytest.mark.asyncio
async def test_live_waiting_no_data(injected_store, excerpt_dir):
    """AC-10e: Backfill all 404 -> status 'waiting for data' and table hidden."""
    _conn, _client, store, _requests = injected_store
    gate = SleepGate()
    recorded_requests = []

    empty_streams_handler = _make_empty_streams_handler(recorded_requests)
    transport = wrap_transport(empty_streams_handler)
    test_clock = datetime(2026, 5, 24, 20, 33, 0, tzinfo=UTC)

    app = PitwallApp(
        config=AppConfig(season=2026, live=True),
        store=store,
        replay_sleep=gate.sleep,
        now=lambda: test_clock,
    )
    app.openf1_transport, app.openf1_sleep = transport, no_wait

    try:
        async with app.run_test() as pilot:
            await app.workers.wait_for_complete()
            await pilot.press("l")
            await pilot.pause()

            # Wait for first sleep (before tick 0 poll)
            for _ in range(100):
                if len(gate.history) >= 1:
                    break
                await pilot.pause()
            else:
                raise AssertionError("Worker did not reach first sleep")  # noqa: TRY003 - the message names the sleep gate the worker missed

            # Release tick 0
            gate.release()

            # Wait for second sleep (tick 0 completed/yielded against all-404 streams)
            for _ in range(100):
                if len(gate.history) >= 2:
                    break
                await pilot.pause()
            else:
                raise AssertionError("Worker did not reach second sleep")  # noqa: TRY003 - the message names the sleep gate the worker missed

            status_widget = app.screen.query_one("#live-status", Static)
            assert str(status_widget.content) == "Live: Race — waiting for data…"
            table_widget = app.screen.query_one("#live-table", DataTable)
            assert table_widget.display is False
    finally:
        for _ in range(10):
            gate.release()


@pytest.mark.asyncio
async def test_live_location_lag(injected_store, excerpt_dir):
    """AC-10f: Location 404s but other streams healthy -> 22 rows shown, map never displays."""
    _conn, _client, store, _requests = injected_store
    gate = SleepGate()
    recorded_requests = []

    # Serve excerpt streams but 404 for location
    base_handler = build_live_handler(excerpt_dir, recorded_requests)

    async def location_404_handler(request: httpx.Request) -> httpx.Response:
        if "location" in str(request.url):
            recorded_requests.append(request)
            return httpx.Response(404, json=[])
        return await base_handler(request)

    transport = wrap_transport(location_404_handler)
    test_clock = datetime(2026, 5, 24, 20, 33, 0, tzinfo=UTC)

    app = PitwallApp(
        config=AppConfig(season=2026, live=True),
        store=store,
        replay_sleep=gate.sleep,
        now=lambda: test_clock,
    )
    app.openf1_transport, app.openf1_sleep = transport, no_wait

    try:
        async with app.run_test() as pilot:
            await app.workers.wait_for_complete()
            await pilot.press("l")
            await pilot.pause()

            for _ in range(100):
                if len(gate.history) >= 1:
                    break
                await pilot.pause()

            # Release tick 0
            gate.release()
            for _ in range(100):
                if len(gate.history) >= 2:
                    break
                await pilot.pause()

            status_widget = app.screen.query_one("#live-status", Static)
            assert str(status_widget.content) == "Live · data to 20:32:15 UTC"

            table_widget = app.screen.query_one("#live-table", DataTable)
            assert table_widget.display is True
            assert table_widget.row_count == 22

            map_widget = app.screen.query_one("#live-map", Static)
            assert map_widget.display is False
    finally:
        for _ in range(10):
            gate.release()


@pytest.mark.asyncio
async def test_live_retrying(injected_store, excerpt_dir):
    """AC-10g: Failing poll after healthy tick 0 -> 'retrying (1)' suffix."""
    _conn, _client, store, _requests = injected_store
    gate = SleepGate()
    recorded_requests = []

    # Healthy tick 0, then fail subsequent streams
    fail_state = False
    base_handler = build_live_handler(excerpt_dir, recorded_requests)

    async def dynamic_handler(request: httpx.Request) -> httpx.Response:
        if fail_state and "sessions" not in str(request.url):
            recorded_requests.append(request)
            raise httpx.ConnectError("API down")  # noqa: TRY003 - the fake transport copies the text of a real connect failure
        return await base_handler(request)

    transport = wrap_transport(dynamic_handler)
    test_clock = datetime(2026, 5, 24, 20, 33, 0, tzinfo=UTC)

    app = PitwallApp(
        config=AppConfig(season=2026, live=True),
        store=store,
        replay_sleep=gate.sleep,
        now=lambda: test_clock,
    )
    app.openf1_transport, app.openf1_sleep = transport, no_wait

    try:
        async with app.run_test() as pilot:
            await app.workers.wait_for_complete()
            await pilot.press("l")
            await pilot.pause()

            for _ in range(100):
                if len(gate.history) >= 1:
                    break
                await pilot.pause()

            # Release tick 0 (healthy)
            gate.release()
            for _ in range(100):
                if len(gate.history) >= 2:
                    break
                await pilot.pause()

            # Now fail next poll (tick 1)
            fail_state = True
            gate.release()
            for _ in range(100):
                if len(gate.history) >= 3:
                    break
                await pilot.pause()

            status_widget = app.screen.query_one("#live-status", Static)
            assert str(status_widget.content) == "Live · data to 20:32:29 UTC · retrying (1)"
    finally:
        for _ in range(10):
            gate.release()


@pytest.mark.asyncio
async def test_live_ended_loop(injected_store, excerpt_dir):
    """AC-10h: Clock stepped past end + 3600 -> Live ended · data to ..."""
    _conn, _client, store, _requests = injected_store
    gate = SleepGate()
    recorded_requests = []

    clock_time = datetime(2026, 5, 24, 20, 33, 0, tzinfo=UTC)

    def clock_step():
        return clock_time

    handler = build_live_handler(excerpt_dir, recorded_requests)
    transport = wrap_transport(handler)

    app = PitwallApp(
        config=AppConfig(season=2026, live=True),
        store=store,
        replay_sleep=gate.sleep,
        now=clock_step,
    )
    app.openf1_transport, app.openf1_sleep = transport, no_wait

    try:
        async with app.run_test() as pilot:
            await app.workers.wait_for_complete()
            await pilot.press("l")
            await pilot.pause()

            for _ in range(100):
                if len(gate.history) >= 1:
                    break
                await pilot.pause()

            # Release tick 0
            gate.release()
            for _ in range(100):
                if len(gate.history) >= 2:
                    break
                await pilot.pause()

            # Step clock past overrun window (end + 3600 = 22:00:00 UTC)
            clock_time = datetime(2026, 5, 24, 22, 0, 1, tzinfo=UTC)

            # Release tick 1, the loop should break immediately on next iteration without yielding
            gate.release()
            await app.screen.workers.wait_for_complete()
            await pilot.pause()

            status_widget = app.screen.query_one("#live-status", Static)
            assert str(status_widget.content) == "Live ended · data to 20:32:29 UTC"
    finally:
        for _ in range(10):
            gate.release()
