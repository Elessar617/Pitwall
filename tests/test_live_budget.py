from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pacing_fakes import (
    DRIVER_ROW,
    SECRET_PASSWORD,
    FakeClock,
    Recorder,
    stream_name,
    token_answer,
    window_maximum,
)

from pitwall.openf1.auth import OpenF1Credentials
from pitwall.openf1.client import OpenF1Client
from pitwall.openf1.live import LiveSource
from pitwall.openf1.models import Session
from pitwall.openf1.pacer import RequestPacer

T0 = datetime(2026, 5, 24, 19, 0, tzinfo=UTC)
SESSION = Session(
    session_key=11291,
    meeting_key=1285,
    session_name="Race",
    date_start=T0,
    date_end=T0 + timedelta(hours=2),
)
CREDS = OpenF1Credentials(username="me", password=SECRET_PASSWORD)
SESSIONS_ROW = {
    "session_key": 11291,
    "meeting_key": 1285,
    "session_name": "Race",
    "date_start": "2026-05-24T19:00:00+00:00",
    "date_end": "2026-05-24T21:00:00+00:00",
}


class Plan:
    """What the fake server answers. Each stream answers 429 `rate_limited` times before it answers 200."""

    def __init__(self, *, rate_limited: int = 0, empty_drivers_ticks: int = 0, delay_s: float = 0.0, clock=None):
        self.rate_limited = rate_limited
        self.empty_drivers_ticks = empty_drivers_ticks
        self.delay_s = delay_s
        self.clock = clock
        self._since_ok: dict[str, int] = {}
        self._drivers_calls = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.clock is not None:
            self.clock.now += self.delay_s
        if request.method == "POST":
            return token_answer()
        name = stream_name(request)
        seen = self._since_ok.get(name, 0)
        if seen < self.rate_limited:
            self._since_ok[name] = seen + 1
            return httpx.Response(429, headers={"Retry-After": "1"}, json={})
        self._since_ok[name] = 0
        return httpx.Response(200, json=self._rows(name))

    def _rows(self, name: str) -> list[dict]:
        if name == "sessions":
            return [SESSIONS_ROW]
        if name == "drivers":
            self._drivers_calls += 1
            return [DRIVER_ROW] if self._drivers_calls > self.empty_drivers_ticks else []
        return []


async def run_live(plan_kwargs: dict, horizon_s: float):
    clock = FakeClock(0.0)
    plan = Plan(clock=clock, **plan_kwargs)
    rec = Recorder(plan, clock)
    client = OpenF1Client(
        transport=rec.transport, sleep=clock.sleep, credentials=CREDS, pacer=RequestPacer(clock=clock)
    )
    source = LiveSource(
        client,
        SESSION,
        sleep=clock.sleep,
        clock=lambda: T0 + timedelta(minutes=10, seconds=clock.now),
    )
    async with client:
        await client.get_sessions("latest")
        async for _tick in source.ticks():
            if clock.now >= horizon_s:
                break
    return rec


async def test_the_first_minute_sends_twenty_two_requests_and_the_worst_window_twenty_six():
    rec = await run_live({}, horizon_s=120.0)

    first_minute = [t for t in rec.starts if t <= 60.0]
    assert len(first_minute) == 22
    assert window_maximum([t for t in rec.starts if t <= 120.0], 60.0) == 26
    assert window_maximum(rec.starts, 1.0) == 3


async def test_seventy_minutes_stay_inside_both_limits_with_two_logins():
    rec = await run_live({}, horizon_s=70 * 60.0)

    assert window_maximum(rec.starts, 60.0) <= 30
    assert window_maximum(rec.starts, 1.0) <= 3
    assert len(rec.posts) == 2
    assert rec.starts[-1] >= 70 * 60.0 - 20.0


@pytest.mark.parametrize(
    "plan_kwargs",
    [{"rate_limited": 2}, {"empty_drivers_ticks": 4}],
    ids=["two-429-before-200", "drivers-empty-four-ticks"],
)
async def test_retries_and_a_late_driver_list_stay_inside_both_limits(plan_kwargs):
    rec = await run_live(plan_kwargs, horizon_s=20 * 60.0)

    assert window_maximum(rec.starts, 60.0) <= 30
    assert window_maximum(rec.starts, 1.0) <= 3


async def test_a_network_delay_does_not_break_the_limits_measured_from_request_ends():
    rec = await run_live({"delay_s": 0.5}, horizon_s=20 * 60.0)

    assert len(rec.starts) == len(rec.ends) > 60
    for i in range(3, len(rec.starts)):
        assert rec.starts[i] >= rec.ends[i - 3] + 1.25
    for i in range(30, len(rec.starts)):
        assert rec.starts[i] >= rec.ends[i - 30] + 60.25
