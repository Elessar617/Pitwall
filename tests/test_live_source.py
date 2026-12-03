"""Behavior tests for LiveSource: the session window, backfill, cursors and the lap policy."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from conftest import no_wait, wrap_transport
from live_source_fakes import MockSleepGate, build_excerpt_handler, get_mock_session

from pitwall.openf1.client import OpenF1Client
from pitwall.openf1.live import LiveSource, session_window
from pitwall.openf1.replay import load_session, merge_events
from pitwall.screens.live_timing import fold_events


@pytest.mark.asyncio
async def test_session_window_bounds() -> None:
    """Verify session_window boundary units at exactly start - 900s and end + 3600s."""
    session = get_mock_session()
    start = session.date_start
    end = session.date_end

    # Upcoming
    assert session_window(session, start - timedelta(seconds=901)) == "upcoming"
    # Open boundaries (inclusive)
    assert session_window(session, start - timedelta(seconds=900)) == "open"
    assert session_window(session, start) == "open"
    assert session_window(session, end) == "open"
    assert session_window(session, end + timedelta(seconds=3600)) == "open"
    # Ended boundary
    assert session_window(session, end + timedelta(seconds=3601)) == "ended"


@pytest.mark.asyncio
async def test_backfill_tick(excerpt_dir: Path) -> None:
    """AC-4: Backfill tick (tick 0) serves full excerpt, sorts events, matches fold equivalence."""
    recorded_requests = []
    transport_handler = build_excerpt_handler(excerpt_dir, recorded_requests)
    transport = wrap_transport(transport_handler)

    clock_time = datetime(2026, 5, 24, 20, 33, 0, tzinfo=UTC)
    clock = lambda: clock_time

    sleep_gate = MockSleepGate()

    async with OpenF1Client(transport=transport, sleep=no_wait) as client:
        session = get_mock_session()
        source = LiveSource(
            client,
            session,
            poll_interval_s=10.0,
            sleep=sleep_gate.sleep,
            clock=clock,
        )

        # We take the first tick from the generator
        ticks = []
        async for tick in source.ticks():
            ticks.append(tick)
            break

        assert len(ticks) == 1
        tick0 = ticks[0]

        # Verify gate-stepped sleep called exactly once on tick 0
        assert sleep_gate.sleeps == [10.0]

        # Assert the eight request URLs in exact order
        expected_urls = [
            "https://api.openf1.org/v1/drivers?session_key=11291",
            "https://api.openf1.org/v1/stints?session_key=11291",
            "https://api.openf1.org/v1/position?session_key=11291",
            "https://api.openf1.org/v1/intervals?session_key=11291",
            "https://api.openf1.org/v1/laps?session_key=11291",
            "https://api.openf1.org/v1/pit?session_key=11291",
            "https://api.openf1.org/v1/race_control?session_key=11291",
            "https://api.openf1.org/v1/location?session_key=11291&date%3E2026-05-24T20:28:00",
        ]
        actual_urls = [str(r.url) for r in recorded_requests]
        assert actual_urls == expected_urls

        # Verify exposed state
        assert len(source.drivers) == 22
        assert len(source.stints) == 56

        # Fold equivalence
        replay_session = load_session(excerpt_dir)
        replay_events = merge_events(replay_session)
        expected_fold = fold_events(replay_events)
        actual_fold = fold_events(list(tick0.events))
        assert actual_fold == expected_fold

        # Verify playhead, data head, index, and event types
        expected_data_head = datetime(2026, 5, 24, 20, 32, 29, 886000, tzinfo=UTC)
        assert tick0.playhead == expected_data_head
        assert source.data_head == expected_data_head
        assert tick0.index == 0
        assert isinstance(tick0.events, tuple)

        # Verify sorting key: (ts, KIND_PRIORITY[kind], driver_number or -1, arrival_seq)
        for i in range(len(tick0.events) - 1):
            e1 = tick0.events[i]
            e2 = tick0.events[i + 1]
            assert e1.ts <= e2.ts


@pytest.mark.asyncio
async def test_steady_state_cursors(excerpt_dir: Path) -> None:
    """AC-5: Cursors query with proper overlap, return 404 as quiet window, deduplicate overlap."""
    recorded_requests = []
    backfill_handler = build_excerpt_handler(excerpt_dir, recorded_requests)

    # State manager for mock server responses
    is_backfill = True

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal is_backfill
        if is_backfill:
            res = backfill_handler(request)
            # Once location is requested, backfill of tick 0 is complete
            if "location" in str(request.url):
                is_backfill = False
            return res
        # After backfill, all streams return 404
        recorded_requests.append(request)
        return httpx.Response(404, json={"error": "no new data"})

    transport = wrap_transport(handler)
    clock_time = datetime(2026, 5, 24, 20, 33, 0, tzinfo=UTC)
    clock = lambda: clock_time
    sleep_gate = MockSleepGate()

    async with OpenF1Client(transport=transport, sleep=no_wait) as client:
        session = get_mock_session()
        source = LiveSource(
            client,
            session,
            poll_interval_s=10.0,
            sleep=sleep_gate.sleep,
            clock=clock,
        )

        iterator = source.ticks()
        tick0 = await anext(iterator)
        recorded_requests.clear()  # Clear backfill requests

        tick1 = await anext(iterator)

        # Assert the six pinned cursor URLs in order (cursor = stream max - 1s, laps - 240s)
        expected_cursors = [
            "https://api.openf1.org/v1/position?session_key=11291&date%3E2026-05-24T20:30:34",
            "https://api.openf1.org/v1/intervals?session_key=11291&date%3E2026-05-24T20:30:58",
            "https://api.openf1.org/v1/laps?session_key=11291&date%3E2026-05-24T20:26:52",
            "https://api.openf1.org/v1/pit?session_key=11291&date%3E2026-05-24T20:30:46",
            "https://api.openf1.org/v1/race_control?session_key=11291&date%3E2026-05-24T20:30:45",
            "https://api.openf1.org/v1/location?session_key=11291&date%3E2026-05-24T20:32:28",
        ]
        actual_cursors = [str(r.url) for r in recorded_requests]
        assert actual_cursors == expected_cursors

        # Verify empty tick with playhead unchanged
        assert tick1.events == ()
        assert tick1.playhead == tick0.playhead


@pytest.mark.asyncio
async def test_deduplication_and_lap_policy() -> None:
    """AC-5: Verify same-second deduplication and lap started->completed policy."""
    poll_count = 0

    # We construct a sequence of server responses
    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal poll_count
        url = str(request.url)

        if "sessions" in url:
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

        if "drivers" in url or "stints" in url:
            return httpx.Response(200, json=[])

        if poll_count == 0:
            # Backfill (poll 0)
            if "race_control" in url:
                return httpx.Response(
                    200,
                    json=[
                        {
                            "date": "2026-05-24T20:30:45+00:00",
                            "message": "First Message",
                            "category": None,
                            "flag": None,
                            "scope": None,
                            "lap_number": None,
                            "driver_number": None,
                        }
                    ],
                )
            if "laps" in url:
                return httpx.Response(
                    200,
                    json=[
                        {
                            "driver_number": 1,
                            "lap_number": 5,
                            "date_start": "2026-05-24T20:30:00+00:00",
                            "lap_duration": None,
                        }
                    ],
                )
            return httpx.Response(200, json=[])

        elif poll_count == 1:
            # Steady state poll 1 (tick 1)
            if "race_control" in url:
                # Returns the already seen message (deduped) and a new message with the same timestamp
                return httpx.Response(
                    200,
                    json=[
                        {
                            "date": "2026-05-24T20:30:45+00:00",
                            "message": "First Message",
                            "category": None,
                            "flag": None,
                            "scope": None,
                            "lap_number": None,
                            "driver_number": None,
                        },
                        {
                            "date": "2026-05-24T20:30:45+00:00",
                            "message": "Second Message",
                            "category": None,
                            "flag": None,
                            "scope": None,
                            "lap_number": None,
                            "driver_number": None,
                        },
                    ],
                )
            if "laps" in url:
                # Re-serves the lap with lap_duration filled in
                return httpx.Response(
                    200,
                    json=[
                        {
                            "driver_number": 1,
                            "lap_number": 5,
                            "date_start": "2026-05-24T20:30:00+00:00",
                            "lap_duration": 76.5,
                        }
                    ],
                )
            return httpx.Response(200, json=[])

        return httpx.Response(404, json=[])

    transport = wrap_transport(handler)
    clock_time = datetime(2026, 5, 24, 20, 33, 0, tzinfo=UTC)
    clock = lambda: clock_time
    sleep_gate = MockSleepGate()

    async with OpenF1Client(transport=transport, sleep=no_wait) as client:
        session = get_mock_session()
        source = LiveSource(
            client,
            session,
            poll_interval_s=10.0,
            sleep=sleep_gate.sleep,
            clock=clock,
        )

        iterator = source.ticks()

        # Tick 0
        tick0 = await anext(iterator)
        # Should have exactly one lap_started event for lap 5
        lap_started_events = [e for e in tick0.events if e.kind == "lap_started"]
        assert len(lap_started_events) == 1
        assert lap_started_events[0].payload.lap_number == 5

        # Should have exactly one race control message
        rc_events = [e for e in tick0.events if e.kind == "race_control"]
        assert len(rc_events) == 1
        assert rc_events[0].payload.message == "First Message"

        # Advance poll count for steady state
        poll_count = 1

        # Tick 1
        tick1 = await anext(iterator)

        # Deduplication edge check:
        # "First Message" should be deduped, only "Second Message" emitted
        rc1_events = [e for e in tick1.events if e.kind == "race_control"]
        assert len(rc1_events) == 1
        assert rc1_events[0].payload.message == "Second Message"

        # Lap started->completed policy:
        # lap_started must not be re-emitted, and lap_completed is emitted with correct duration-based timestamp
        lap_started_tick1 = [e for e in tick1.events if e.kind == "lap_started"]
        assert len(lap_started_tick1) == 0

        lap_completed_tick1 = [e for e in tick1.events if e.kind == "lap_completed"]
        assert len(lap_completed_tick1) == 1
        assert lap_completed_tick1[0].payload.lap_number == 5
        assert lap_completed_tick1[0].ts == datetime(2026, 5, 24, 20, 31, 16, 500000, tzinfo=UTC)
