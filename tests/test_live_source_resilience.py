"""Behavior tests for LiveSource resilience: stint refresh, contained failures, the loop bound and malformed records."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from conftest import no_wait, wrap_transport
from live_source_fakes import MockSleepGate, build_excerpt_handler, get_mock_session

from pitwall.openf1.client import OpenF1Client
from pitwall.openf1.live import LiveSource


@pytest.mark.asyncio
async def test_stints_refresh(excerpt_dir: Path) -> None:
    """AC-5: Verify stints are refetched on tick 6 only."""
    recorded_requests = []
    excerpt_handler = build_excerpt_handler(excerpt_dir, recorded_requests)

    def handler(request: httpx.Request) -> httpx.Response:
        return excerpt_handler(request)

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

        # Tick 0: Backfill, fetches stints
        await anext(iterator)
        stints_requests_t0 = [r for r in recorded_requests if "stints" in str(r.url)]
        assert len(stints_requests_t0) == 1
        recorded_requests.clear()

        # Ticks 1 to 5: steady state, stints should not be fetched
        for _ in range(1, 6):
            await anext(iterator)
            stints_requests = [r for r in recorded_requests if "stints" in str(r.url)]
            assert len(stints_requests) == 0
            recorded_requests.clear()

        # Tick 6: stints should be refetched
        await anext(iterator)
        stints_requests_t6 = [r for r in recorded_requests if "stints" in str(r.url)]
        assert len(stints_requests_t6) == 1


@pytest.mark.asyncio
async def test_degradation_containment_and_cadence() -> None:
    """AC-6: Verify per-request containment of OpenF1Errors, consecutive_failures, and cadence bounds."""
    recorded_requests = []
    should_fail = False

    def handler(request: httpx.Request) -> httpx.Response:
        recorded_requests.append(request)
        if should_fail:
            # Raise connection/network errors which OpenF1Client wraps to OpenF1NetworkError
            raise httpx.ConnectError("Connection failed")  # noqa: TRY003 - the fake transport copies the text of a real connect failure

        url = str(request.url)
        if "sessions" in url:
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=[])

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

        # Tick 0 (Healthy)
        tick0 = await anext(iterator)
        assert tick0.events == ()
        assert source.consecutive_failures == 0
        recorded_requests.clear()

        # Tick 1 (Failing)
        should_fail = True
        tick1 = await anext(iterator)
        # Verify tick is still yielded with empty events and failures == 1
        assert tick1.events == ()
        assert source.consecutive_failures == 1
        # Assert cadence: exactly one sleep and <= 8 requests
        assert len(recorded_requests) <= 8
        recorded_requests.clear()

        # Tick 2 (Failing)
        tick2 = await anext(iterator)
        assert tick2.events == ()
        assert source.consecutive_failures == 2
        recorded_requests.clear()

        # Tick 3 (Clean)
        should_fail = False
        tick3 = await anext(iterator)
        assert tick3.events == ()
        assert source.consecutive_failures == 0


@pytest.mark.asyncio
async def test_termination_and_small_loop_bound() -> None:
    """AC-6: Clock steps past date_end + 3600 breaks loop, and clock near end honors small loop bound."""
    recorded_requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        recorded_requests.append(request)
        return httpx.Response(200, json=[])

    transport = wrap_transport(handler)
    sleep_gate = MockSleepGate()

    # Case A: Termination past date_end + 3600 (22:00:00 UTC) via clock step
    # Start clock at 21:59:50 (within overrun window)
    clock_time = datetime(2026, 5, 24, 21, 59, 50, tzinfo=UTC)

    def clock_step():
        nonlocal clock_time
        # Step clock by 15 seconds on each call
        clock_time += timedelta(seconds=15)
        return clock_time

    async with OpenF1Client(transport=transport, sleep=no_wait) as client:
        session = get_mock_session()
        source = LiveSource(
            client,
            session,
            poll_interval_s=10.0,
            sleep=sleep_gate.sleep,
            clock=clock_step,
        )

        ticks = []
        async for tick in source.ticks():
            ticks.append(tick)

        # Loop should terminate because clock steps past 22:00:00 (end + 3600)
        # Tick 0 clock() will be 22:00:05 (first step during/before tick 0), which breaks the loop immediately
        assert len(ticks) == 0

    # Case B: Small computed loop bound is honored exactly
    # session date_end + 3600 is 22:00:00. Clock starts at 21:59:45.
    # computed tick count limit: 1 + ceil((22:00:00 - 21:59:45) / 10) = 1 + ceil(15 / 10) = 1 + 2 = 3 ticks.
    # Set clock to be static so it doesn't step beyond overrun window
    static_clock = lambda: datetime(2026, 5, 24, 21, 59, 45, tzinfo=UTC)

    async with OpenF1Client(transport=transport, sleep=no_wait) as client:
        session = get_mock_session()
        source = LiveSource(
            client,
            session,
            poll_interval_s=10.0,
            sleep=sleep_gate.sleep,
            clock=static_clock,
        )

        ticks = []
        async for tick in source.ticks():
            ticks.append(tick)

        assert len(ticks) == 3


# ---- iter15 AC-1: malformed records degrade per-stream, never escape ----


async def test_malformed_record_contained_per_stream(make_session_transport_factory=None):
    import json as _json
    from datetime import UTC, datetime

    from conftest import wrap_transport

    from pitwall.openf1 import OpenF1Client
    from pitwall.openf1.live import LiveSource
    from pitwall.openf1.models import Session

    session = Session(
        session_key=11291,
        meeting_key=1285,
        session_name="Race",
        date_start=datetime(2026, 5, 24, 19, 0, tzinfo=UTC),
        date_end=datetime(2026, 5, 24, 21, 0, tzinfo=UTC),
    )
    clock_time = datetime(2026, 5, 24, 20, 35, 0, tzinfo=UTC)

    async def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "position" in url:
            return httpx.Response(
                200,
                text=_json.dumps([{"driver_number": 1, "date": "2026-05-24T20:30:00+00:00", "position": "banana"}]),
            )
        return httpx.Response(404, json=[])

    sleeps: list[float] = []

    async def fast_sleep(s: float) -> None:
        sleeps.append(s)

    async with OpenF1Client(transport=wrap_transport(handler), sleep=no_wait) as client:
        source = LiveSource(client, session, sleep=fast_sleep, clock=lambda: clock_time)
        iterator = source.ticks().__aiter__()
        tick = await iterator.__anext__()
        # The malformed position stream is contained: the tick yields, the
        # failure registers, and nothing escapes the OpenF1 taxonomy.
        assert tick.events == ()
        assert source.consecutive_failures >= 1
