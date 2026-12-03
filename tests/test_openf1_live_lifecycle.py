"""Behavior tests for the live OpenF1 screen lifecycle: chassis isolation, leaving the screen and the lap cursor."""

import asyncio
from datetime import UTC, datetime

import httpx
import pytest
from conftest import no_wait, wrap_transport
from live_timing_fakes import SleepGate, build_live_handler

from pitwall.app import PitwallApp
from pitwall.config import AppConfig


@pytest.mark.asyncio
async def test_live_chassis_isolation(injected_store, excerpt_dir):
    """AC-10i: Subtitle and Jolpica requests isolated from live worker."""
    _conn, _client, store, requests_log = injected_store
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
            await pilot.pause()

            # Jolpica requests should be 3
            assert len(requests_log) == 3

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

            # Step clock past overrun window
            clock_time = datetime(2026, 5, 24, 22, 0, 1, tzinfo=UTC)
            gate.release()
            await app.screen.workers.wait_for_complete()
            await pilot.pause()

            # Isolation check
            assert app.sub_title == "season 2026 · data as of 14:30 UTC"
            assert len(requests_log) == 3
    finally:
        for _ in range(10):
            gate.release()


@pytest.mark.asyncio
async def test_live_wander_away_cancels(injected_store, excerpt_dir, monkeypatch):
    """Adversary C1: screen switch cancels live worker and closes client."""
    _conn, _client, store, _requests = injected_store
    gate = SleepGate()
    recorded_requests = []

    handler = build_live_handler(excerpt_dir, recorded_requests)
    transport = wrap_transport(handler)

    transport_closed = False
    original_aclose = transport.aclose

    async def tracking_aclose():
        nonlocal transport_closed
        transport_closed = True
        await original_aclose()

    transport.aclose = tracking_aclose

    clients = []
    from pitwall.openf1 import OpenF1Client

    original_init = OpenF1Client.__init__

    def new_init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        clients.append(self)

    monkeypatch.setattr(OpenF1Client, "__init__", new_init)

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

            # Press 'l' to mount LiveTimingScreen
            await pilot.press("l")
            await pilot.pause()

            # Wait for worker to reach first sleep (pre-tick-0)
            for _ in range(100):
                if len(gate.history) >= 1:
                    break
                await pilot.pause()
            else:
                raise AssertionError("Worker did not reach first sleep")  # noqa: TRY003 - the message names the sleep gate the worker missed

            # Release tick 0
            gate.release()
            for _ in range(100):
                if len(gate.history) >= 2:
                    break
                await pilot.pause()
            else:
                raise AssertionError("Worker did not reach second sleep")  # noqa: TRY003 - the message names the sleep gate the worker missed

            # Wander away by pressing 's' (Schedule Screen)
            await pilot.press("s")
            await pilot.pause()

            # Let the event loop run for cancellation to process
            for _ in range(10):
                await pilot.pause()

            # The live worker must cancel and close client/transport
            assert transport_closed is True
            assert len(clients) > 0
            assert all(c.client.is_closed for c in clients)
    finally:
        for _ in range(10):
            gate.release()


@pytest.mark.asyncio
async def test_live_lap_cursor_edge_backfill():  # noqa: C901 - scenario-handler breadth is intentional
    """Adversary C3: Lap completion at the exact lap-cursor window edge (date_start == cursor-240s) is not lost."""
    from pitwall.openf1 import OpenF1Client
    from pitwall.openf1.live import LiveSource
    from pitwall.openf1.models import Session

    session = Session(
        session_key=11291,
        meeting_key=1285,
        session_name="Race",
        date_start=datetime(2026, 5, 24, 19, 0, 0, tzinfo=UTC),
        date_end=datetime(2026, 5, 24, 21, 0, 0, tzinfo=UTC),
    )

    urls_requested = []

    async def transport_handler(request: httpx.Request) -> httpx.Response:  # noqa: C901 - mock API surface
        url_str = str(request.url)
        urls_requested.append(url_str)

        # Default responses for other endpoints
        if "sessions" in url_str:
            return httpx.Response(200, json=[])
        if "drivers" in url_str:
            return httpx.Response(200, json=[])
        if "stints" in url_str:
            return httpx.Response(200, json=[])
        if "position" in url_str:
            return httpx.Response(200, json=[])
        if "intervals" in url_str:
            return httpx.Response(200, json=[])
        if "pit" in url_str:
            return httpx.Response(200, json=[])
        if "race_control" in url_str:
            return httpx.Response(200, json=[])
        if "location" in url_str:
            return httpx.Response(200, json=[])

        # Laps stream handling
        if "laps" in url_str:
            if "date%3E" in url_str:
                # Operator lives percent-encoded in the param NAME with the
                # value inline (no '='): extract by prefix from the raw query.
                date_gt_str = url_str.split("date%3E", 1)[1].split("&", 1)[0]
                if date_gt_str:
                    laps = []
                    # Lap 10: date_start exactly cursor-240s.
                    # Since query is strict date > date_gt_str, it is excluded if date_gt_str >= "2026-05-24T20:30:00"
                    if date_gt_str < "2026-05-24T20:30:00":
                        laps.append(
                            {
                                "session_key": 11291,
                                "meeting_key": 1285,
                                "driver_number": 1,
                                "lap_number": 10,
                                "date_start": "2026-05-24T20:30:00+00:00",
                                "lap_duration": 76.5,
                            }
                        )
                    if date_gt_str < "2026-05-24T20:34:00":
                        laps.append(
                            {
                                "session_key": 11291,
                                "meeting_key": 1285,
                                "driver_number": 1,
                                "lap_number": 11,
                                "date_start": "2026-05-24T20:34:00+00:00",
                                "lap_duration": None,
                            }
                        )
                    return httpx.Response(200, json=laps)
            else:
                # Tick 0 query: no date filter.
                return httpx.Response(
                    200,
                    json=[
                        {
                            "session_key": 11291,
                            "meeting_key": 1285,
                            "driver_number": 1,
                            "lap_number": 10,
                            "date_start": "2026-05-24T20:30:00+00:00",
                            "lap_duration": None,
                        },
                        {
                            "session_key": 11291,
                            "meeting_key": 1285,
                            "driver_number": 1,
                            "lap_number": 11,
                            "date_start": "2026-05-24T20:34:00+00:00",
                            "lap_duration": None,
                        },
                    ],
                )

        return httpx.Response(404, json=[])

    transport = wrap_transport(transport_handler)
    clock_time = datetime(2026, 5, 24, 20, 35, 0, tzinfo=UTC)

    async with OpenF1Client(transport=transport, sleep=no_wait) as client:
        source = LiveSource(
            client,
            session,
            sleep=lambda s: asyncio.sleep(0.001),
            clock=lambda: clock_time,
        )

        iterator = source.ticks().__aiter__()

        tick0 = await iterator.__anext__()
        lap_started_events = [e for e in tick0.events if e.kind == "lap_started"]
        lap_completed_events = [e for e in tick0.events if e.kind == "lap_completed"]
        assert len(lap_started_events) == 2
        assert len(lap_completed_events) == 0

        tick1 = await iterator.__anext__()
        lap_completed_events_tick1 = [e for e in tick1.events if e.kind == "lap_completed"]
        assert len(lap_completed_events_tick1) == 1
        assert lap_completed_events_tick1[0].payload.lap_number == 10


@pytest.mark.asyncio
async def test_live_backfill_benchmark():  # noqa: C901 - scenario-handler breadth is intentional
    """AC-14: One LiveSource backfill tick over 25,000 synthetic records completes < 2.0 s."""
    import time

    from pitwall.openf1 import OpenF1Client
    from pitwall.openf1.live import LiveSource
    from pitwall.openf1.models import Session

    # 25,000 synthetic records:
    position_data = [
        {"date": "2026-05-24T20:30:00+00:00", "driver_number": i % 20 + 1, "position": i % 20 + 1} for i in range(5000)
    ]
    interval_data = [
        {"date": "2026-05-24T20:30:00+00:00", "driver_number": i % 20 + 1, "gap_to_leader": 0.0, "interval": 0.0}
        for i in range(5000)
    ]
    lap_data = [
        {
            "date_start": "2026-05-24T20:30:00+00:00",
            "driver_number": i % 20 + 1,
            "lap_number": i // 20 + 1,
            "lap_duration": 75.0,
        }
        for i in range(5000)
    ]
    location_data = [
        {"date": "2026-05-24T20:30:00+00:00", "driver_number": i % 20 + 1, "x": 100.0, "y": 200.0} for i in range(5000)
    ]
    stint_data = [
        {"driver_number": i % 20 + 1, "stint_number": i // 20 + 1, "compound": "SOFT", "lap_start": 1, "lap_end": 10}
        for i in range(4000)
    ]
    pit_data = [
        {
            "date": "2026-05-24T20:30:00+00:00",
            "driver_number": i % 20 + 1,
            "lap_number": i // 20 + 1,
            "pit_duration": 22.5,
        }
        for i in range(500)
    ]
    rc_data = [{"date": "2026-05-24T20:30:00+00:00", "message": "GREEN FLAG"} for i in range(500)]

    total_records = (
        len(position_data)
        + len(interval_data)
        + len(lap_data)
        + len(location_data)
        + len(stint_data)
        + len(pit_data)
        + len(rc_data)
    )
    assert total_records == 25000

    async def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        if "drivers" in url_str:
            return httpx.Response(
                200,
                json=[
                    {"driver_number": i, "name_acronym": f"DRV{i}", "full_name": f"Driver {i}", "team_name": "Team"}
                    for i in range(1, 21)
                ],
            )
        if "stints" in url_str:
            return httpx.Response(200, json=stint_data)
        if "position" in url_str:
            return httpx.Response(200, json=position_data)
        if "intervals" in url_str:
            return httpx.Response(200, json=interval_data)
        if "laps" in url_str:
            return httpx.Response(200, json=lap_data)
        if "pit" in url_str:
            return httpx.Response(200, json=pit_data)
        if "race_control" in url_str:
            return httpx.Response(200, json=rc_data)
        if "location" in url_str:
            return httpx.Response(200, json=location_data)
        return httpx.Response(404, json=[])

    transport = wrap_transport(handler)

    session = Session(
        session_key=11291,
        meeting_key=1285,
        session_name="Race",
        date_start=datetime(2026, 5, 24, 19, 0, 0, tzinfo=UTC),
        date_end=datetime(2026, 5, 24, 21, 0, 0, tzinfo=UTC),
    )

    clock_time = datetime(2026, 5, 24, 20, 35, 0, tzinfo=UTC)

    async with OpenF1Client(transport=transport, sleep=no_wait) as client:
        source = LiveSource(
            client,
            session,
            sleep=lambda s: asyncio.sleep(0.001),
            clock=lambda: clock_time,
        )

        start_time = time.perf_counter()
        async for _tick in source.ticks():
            break
        duration = time.perf_counter() - start_time

        assert duration < 2.0, f"Benchmark failed: backfill tick took {duration:.3f}s (max 2.0s)"
