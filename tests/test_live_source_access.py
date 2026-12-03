from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pacing_fakes import DRIVER_ROW, SECRET_PASSWORD, FakeClock, Recorder, stream_name, token_answer

from pitwall.openf1 import live
from pitwall.openf1.auth import OpenF1Credentials
from pitwall.openf1.client import OpenF1Client
from pitwall.openf1.errors import OpenF1AccessDeniedError, OpenF1LoginError
from pitwall.openf1.live import LIVE_POLL_INTERVAL_S, STINTS_REFRESH_TICKS, LiveSource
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


def build_source(handler, *, creds=None, session=SESSION, start_offset_s=1800.0):
    clock = FakeClock(0.0)
    rec = Recorder(handler, clock)
    client = OpenF1Client(
        transport=rec.transport, sleep=clock.sleep, credentials=creds, pacer=RequestPacer(clock=clock)
    )
    source = LiveSource(
        client,
        session,
        sleep=clock.sleep,
        clock=lambda: T0 + timedelta(seconds=start_offset_s + clock.now),
    )
    return source, rec, client


async def take(source: LiveSource, count: int):
    ticks = []
    async for tick in source.ticks():
        ticks.append(tick)
        if len(ticks) >= count:
            break
    return ticks


def answer_with(statuses: dict[str, int], default=200, drivers=None):
    """200 with an empty list unless the stream name is in `statuses`."""

    def handler(request):
        name = stream_name(request)
        status = statuses.get(name, default)
        if status == 200:
            return httpx.Response(200, json=[DRIVER_ROW] if name == "drivers" and drivers is None else (drivers or []))
        return httpx.Response(status, json={})

    return handler


def test_poll_interval_is_fifteen_seconds_and_the_other_constants_stay():
    assert LIVE_POLL_INTERVAL_S == 15.0
    assert STINTS_REFRESH_TICKS == 6
    assert live.MAX_LIVE_TICKS == 2160
    assert live.LIVE_LOCATION_BACKFILL_S == 300.0


async def test_live_source_defaults_to_the_fifteen_second_interval():
    source, _, client = build_source(answer_with({}))
    async with client:
        assert source.poll_interval_s == 15.0


async def test_drivers_are_asked_for_on_every_tick_until_rows_arrive_then_never_again():
    served = iter([[], [], [DRIVER_ROW], [DRIVER_ROW], [DRIVER_ROW]])
    calls = 0

    def handler(request):
        nonlocal calls
        if stream_name(request) == "drivers":
            calls += 1
            return httpx.Response(200, json=next(served))
        return httpx.Response(200, json=[])

    source, _, client = build_source(handler)
    async with client:
        await take(source, 5)

    assert calls == 3
    assert [d.driver_number for d in source.drivers] == [1]


async def test_a_failed_drivers_request_is_retried_and_counts_as_a_failure_of_the_tick():
    answers = iter([httpx.Response(500, json={}), httpx.Response(200, json=[DRIVER_ROW])])
    calls = 0

    def handler(request):
        nonlocal calls
        if stream_name(request) == "drivers":
            calls += 1
            return next(answers)
        return httpx.Response(200, json=[])

    source, _, client = build_source(handler)
    async with client:
        ticks = source.ticks()
        await anext(ticks)
        failures_after_first = source.consecutive_failures
        drivers_after_first = source.drivers
        await anext(ticks)
        await ticks.aclose()

    assert failures_after_first == 1
    assert drivers_after_first == ()
    assert calls == 2
    assert [d.driver_number for d in source.drivers] == [1]
    assert source.consecutive_failures == 0


async def test_an_empty_drivers_answer_is_not_a_failure():
    source, _, client = build_source(answer_with({}, drivers=[]))
    async with client:
        await take(source, 1)

    assert source.drivers == ()
    assert source.consecutive_failures == 0


@pytest.mark.parametrize("status", [401, 403])
async def test_a_tick_where_every_request_is_refused_stops_the_loop(status):
    source, rec, client = build_source(answer_with({}, default=status))
    async with client:
        ticks = [tick async for tick in source.ticks()]

    assert len(ticks) == 1
    assert isinstance(source.refusal, OpenF1AccessDeniedError)
    assert source.refusal.status == status
    assert len(rec.requests) == 8


@pytest.mark.parametrize(
    "other",
    [200, 404, 500, 503],
    ids=["success", "not-found", "server-error", "unavailable"],
)
async def test_one_request_that_is_not_refused_keeps_the_loop_going(other):
    source, _, client = build_source(answer_with({"location": other}, default=403))
    async with client:
        ticks = await take(source, 3)

    assert len(ticks) == 3
    assert source.refusal is None


async def test_one_network_error_keeps_the_loop_going():
    def handler(request):
        if stream_name(request) == "location":
            raise httpx.ConnectError("down")
        return httpx.Response(403, json={})

    source, _, client = build_source(handler)
    async with client:
        ticks = await take(source, 3)

    assert len(ticks) == 3
    assert source.refusal is None


async def test_a_source_that_meets_no_refusal_ends_as_before():
    source, _, client = build_source(answer_with({}), start_offset_s=2 * 3600 + 3600 - 40)
    async with client:
        ticks = [tick async for tick in source.ticks()]

    # Ticks run 25 s and 10 s before the end limit. The third poll sleep passes the limit and ends the loop.
    assert len(ticks) == 2
    assert source.refusal is None


def login_failing(status):
    def handler(request):
        if request.method == "POST":
            return httpx.Response(status, json={})
        return httpx.Response(200, json=[])

    return handler


@pytest.mark.parametrize("status", [400, 401, 403, 422])
async def test_a_rejected_login_on_every_request_stops_the_loop(status):
    source, _, client = build_source(login_failing(status), creds=CREDS)
    async with client:
        ticks = [tick async for tick in source.ticks()]

    assert len(ticks) == 1
    assert isinstance(source.refusal, OpenF1LoginError)
    assert source.refusal.status == status


@pytest.mark.parametrize("status", [500, 429])
async def test_a_login_failure_that_is_not_a_rejection_adds_a_failure_and_goes_on(status):
    source, _, client = build_source(login_failing(status), creds=CREDS)
    async with client:
        ticks = source.ticks()
        await anext(ticks)
        failures = source.consecutive_failures
        await anext(ticks)
        await anext(ticks)
        await ticks.aclose()

    assert failures == 1
    assert source.consecutive_failures == 3
    assert source.refusal is None


async def test_a_login_that_works_again_lets_the_loop_recover():
    posts = 0

    def handler(request):
        nonlocal posts
        if request.method == "POST":
            posts += 1
            return httpx.Response(500, json={}) if posts <= 8 else token_answer()
        return httpx.Response(200, json=[])

    source, _, client = build_source(handler, creds=CREDS)
    async with client:
        ticks = source.ticks()
        await anext(ticks)
        assert source.consecutive_failures == 1
        await anext(ticks)
        await ticks.aclose()

    assert source.consecutive_failures == 0
    assert source.refusal is None
