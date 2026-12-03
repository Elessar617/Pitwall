"""Behavior tests for the LiveSource location buffer: accumulation, order, the cap and the stop after the outline."""

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from conftest import no_wait, wrap_transport
from live_source_fakes import MockSleepGate, build_excerpt_handler, get_mock_session

from pitwall.openf1.client import OpenF1Client
from pitwall.openf1.live import LiveSource


@pytest.mark.asyncio
async def test_location_accumulation_and_outline_readiness(excerpt_dir: Path) -> None:
    """AC-7: Verify outline readiness thresholds, take_outline_points clears, latest_location out-of-order replacement."""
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

        iterator = source.ticks()
        await anext(iterator)

        # After AC-4 backfill tick:
        # 1. outline_ready is True (span 150.14 s >= 150.0, count 567 >= 500)
        assert source.outline_ready is True

        # 2. take_outline_points() returns the 567 points and clears the buffer
        points = source.take_outline_points()
        assert len(points) == 567
        assert isinstance(points, tuple)

        # Second call returns empty tuple
        assert source.take_outline_points() == ()

        # 3. latest_location() returns fresh dict and contains correct driver latest point
        loc_dict = source.latest_location()
        assert isinstance(loc_dict, dict)
        # Should be a fresh dict per call
        assert loc_dict is not source.latest_location()

        driver_1_point = loc_dict[1]
        assert driver_1_point.driver_number == 1
        assert driver_1_point.date == datetime(2026, 5, 24, 20, 32, 29, 886000, tzinfo=UTC)
        assert driver_1_point.x == -472.0
        assert driver_1_point.y == 16521.0


@pytest.mark.asyncio
async def test_location_out_of_order_tolerance() -> None:
    """AC-7: Verify out-of-order tolerance and equal-ts later-fetch wins policy."""
    recorded_requests = []
    points_to_serve = []

    def handler(request: httpx.Request) -> httpx.Response:
        recorded_requests.append(request)
        if "location" in str(request.url):
            return httpx.Response(200, json=points_to_serve)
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

        # Poll 1: Serve a new point
        points_to_serve = [{"date": "2026-05-24T20:30:00.000000+00:00", "driver_number": 1, "x": 10.0, "y": 20.0}]
        await anext(iterator)
        loc = source.latest_location()
        assert loc[1].x == 10.0

        # Poll 2: Older point arrives (out-of-order). Date is 20:29:50 (older).
        # Newer point (20:30:00) should be kept.
        points_to_serve = [{"date": "2026-05-24T20:29:50.000000+00:00", "driver_number": 1, "x": 5.0, "y": 5.0}]
        await anext(iterator)
        loc = source.latest_location()
        assert loc[1].x == 10.0  # Kept newer point

        # Poll 3: Equal timestamp, new coordinates.
        # Equal-ts later-fetch wins.
        points_to_serve = [{"date": "2026-05-24T20:30:00.000000+00:00", "driver_number": 1, "x": 15.0, "y": 25.0}]
        await anext(iterator)
        loc = source.latest_location()
        assert loc[1].x == 15.0  # Replaced because date >= held date


def _location_records(count):
    """`count` location records, one per second, for driver 1."""
    return [
        {"date": f"2026-05-24T20:30:0{i}.000000+00:00", "driver_number": 1, "x": float(i), "y": float(i)}
        for i in range(count)
    ]


class _LocationServer:
    """A mock server that answers the location stream with `points_to_serve`, which a test can change."""

    def __init__(self):
        self.recorded_requests = []
        self.points_to_serve = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.recorded_requests.append(request)
        if "location" in str(request.url):
            return httpx.Response(200, json=self.points_to_serve)
        return httpx.Response(200, json=[])


@pytest.mark.asyncio
async def test_location_buffer_cap_readiness() -> None:
    """AC-7: Verify location_buffer_cap readiness on count alone and not-ready paths."""
    server = _LocationServer()
    transport = wrap_transport(server)
    clock_time = datetime(2026, 5, 24, 20, 33, 0, tzinfo=UTC)
    clock = lambda: clock_time
    sleep_gate = MockSleepGate()

    async with OpenF1Client(transport=transport, sleep=no_wait) as client:
        session = get_mock_session()

        # Test Case A: location_buffer_cap=10 readiness on count alone
        source_cap = LiveSource(
            client,
            session,
            poll_interval_s=10.0,
            sleep=sleep_gate.sleep,
            clock=clock,
            location_buffer_cap=10,
        )

        iterator = source_cap.ticks()

        # Serve 10 points with small span (e.g. 5 seconds span)
        server.points_to_serve = _location_records(10)
        await anext(iterator)

        # Should be ready because count (10) >= location_buffer_cap (10)
        assert source_cap.outline_ready is True
        assert len(source_cap.take_outline_points()) == 10

    async with OpenF1Client(transport=transport, sleep=no_wait) as client:
        # Test Case B: Not ready when both span and count thresholds are not met
        source_not_ready = LiveSource(
            client,
            session,
            poll_interval_s=10.0,
            sleep=sleep_gate.sleep,
            clock=clock,
        )
        iterator = source_not_ready.ticks()

        # Serve 5 points with 5 seconds span (span 5 < 150, count 5 < 500)
        server.points_to_serve = _location_records(5)
        await anext(iterator)
        assert source_not_ready.outline_ready is False

        # Test Case C: Not ready when location 404s (empty list)
        server.points_to_serve = []
        await anext(iterator)
        assert source_not_ready.outline_ready is False


async def test_location_buffer_stops_after_outline_taken(db_conn, make_gated_transport):
    """iter15 PERF-1: once the outline is consumed, the buffer stays empty
    while latest_location keeps updating (markers unaffected)."""
    import json as _json
    from datetime import UTC, datetime, timedelta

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
    base = datetime(2026, 5, 24, 20, 0, tzinfo=UTC)
    poll_count = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal poll_count
        url = str(request.url)
        if "location" in url:
            poll_count += 1
            pts = [
                {
                    "driver_number": 1,
                    "date": (base + timedelta(seconds=poll_count * 200 + i)).isoformat(),
                    "x": float(i),
                    "y": float(i),
                }
                for i in range(600)
            ]
            return httpx.Response(200, text=_json.dumps(pts))
        return httpx.Response(404, json=[])

    clock_now = base + timedelta(minutes=40)

    async def fast_sleep(s: float) -> None:
        pass

    async with OpenF1Client(transport=wrap_transport(handler), sleep=no_wait) as client:
        source = LiveSource(client, session, sleep=fast_sleep, clock=lambda: clock_now, location_buffer_cap=1200)
        iterator = source.ticks().__aiter__()
        await iterator.__anext__()
        await iterator.__anext__()
        assert source.outline_ready is True
        taken = source.take_outline_points()
        assert len(taken) > 0

        # Subsequent polls must NOT refill the buffer...
        await iterator.__anext__()
        await iterator.__anext__()
        assert source.take_outline_points() == ()
        # ...while the marker feed keeps tracking the newest point.
        latest = source.latest_location()
        assert 1 in latest
