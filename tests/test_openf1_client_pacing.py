import asyncio

import httpx
import pytest
from conftest import wrap_transport
from pacing_fakes import SECRET_PASSWORD, FakeClock, Recorder, data_or_token, token_answer

from pitwall.openf1.auth import OpenF1Credentials
from pitwall.openf1.client import RETRY_AFTER_MAX_S, OpenF1Client
from pitwall.openf1.errors import OpenF1RateLimitedError
from pitwall.openf1.pacer import RequestPacer

CREDS = OpenF1Credentials(username="me", password=SECRET_PASSWORD)


def slow_clock_handler(clock: FakeClock, inner, delay: float = 2.0):
    """Answer after `delay` seconds of clock time, so the pacer never has to wait in a Retry-After test."""

    def handler(request):
        clock.now += delay
        return inner(request)

    return handler


def test_retry_after_cap_is_thirty_seconds():
    assert RETRY_AFTER_MAX_S == 30.0


@pytest.mark.parametrize(
    ("header", "expected"),
    [("2", 2.0), ("0", 0.0), ("3600", 30.0), ("1.5", 1.5), ("30", 30.0)],
)
async def test_429_with_a_numeric_retry_after_waits_that_long_capped(header, expected):
    clock = FakeClock()
    answers = iter([httpx.Response(429, headers={"Retry-After": header}), httpx.Response(200, json=[])])
    rec = Recorder(slow_clock_handler(clock, lambda r: next(answers)), clock)
    retry_waits = FakeClock()

    async def sleep(seconds: float) -> None:
        retry_waits.waits.append(seconds)

    client = OpenF1Client(transport=rec.transport, sleep=sleep, pacer=RequestPacer(clock=clock))
    async with client:
        await client.get_laps(1)

    assert retry_waits.waits == [expected]


@pytest.mark.parametrize("header", [None, "-1", "abc", "Wed, 21 Oct 2026 07:28:00 GMT", ""])
async def test_429_without_a_usable_retry_after_backs_off_one_two_four_then_raises(header):
    clock = FakeClock()
    headers = {} if header is None else {"Retry-After": header}
    rec = Recorder(slow_clock_handler(clock, lambda r: httpx.Response(429, headers=headers)), clock)
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    client = OpenF1Client(transport=rec.transport, sleep=sleep, pacer=RequestPacer(clock=clock))
    async with client:
        with pytest.raises(OpenF1RateLimitedError):
            await client.get_laps(1)

    assert waits == [1.0, 2.0, 4.0]
    assert len(rec.requests) == 4


async def test_client_without_a_pacer_makes_its_own():
    async with OpenF1Client(transport=Recorder(data_or_token()).transport) as client:
        assert isinstance(client.pacer, RequestPacer)


async def test_seven_requests_without_network_delay_start_on_the_pacer_schedule():
    clock = FakeClock()
    rec = Recorder(data_or_token(), clock)
    client = OpenF1Client(
        transport=rec.transport, sleep=clock.sleep, credentials=CREDS, pacer=RequestPacer(clock=clock)
    )

    async with client:
        for _ in range(6):
            await client.get_laps(1)

    assert rec.requests[0].method == "POST"
    assert rec.starts == [0, 0, 0, 1.25, 1.25, 1.25, 2.5]


async def test_seven_requests_with_a_network_delay_start_after_the_end_of_the_request_three_before():
    clock = FakeClock()
    inner = data_or_token()
    rec = Recorder(slow_clock_handler(clock, inner, delay=0.5), clock)
    client = OpenF1Client(
        transport=rec.transport, sleep=clock.sleep, credentials=CREDS, pacer=RequestPacer(clock=clock)
    )

    async with client:
        for _ in range(6):
            await client.get_laps(1)

    assert rec.starts == [0, 0.5, 1.0, 1.75, 2.25, 2.75, 3.5]
    for i in range(3, 7):
        assert rec.starts[i] >= rec.ends[i - 3] + 1.25


async def test_frozen_clock_keeps_the_history_and_asks_for_the_planned_waits():
    clock = FakeClock()
    pacer = RequestPacer(clock=clock)
    rec = Recorder(data_or_token(), clock)
    client = OpenF1Client(transport=rec.transport, sleep=clock.frozen_sleep, credentials=CREDS, pacer=pacer)

    async with client:
        for _ in range(6):
            await client.get_laps(1)

    assert pacer.history == (0, 0, 0, 1.25, 1.25, 1.25, 2.5)
    assert clock.waits == [1.25, 1.25, 1.25, 2.5]


async def test_the_429_retry_and_the_401_resend_each_take_a_slot():
    clock = FakeClock()
    pacer = RequestPacer(clock=clock)
    answers = iter([429, 401, 200])

    def handler(request):
        if request.method == "POST":
            return token_answer()
        return httpx.Response(next(answers), json=[])

    rec = Recorder(handler, clock)
    client = OpenF1Client(transport=rec.transport, sleep=clock.sleep, credentials=CREDS, pacer=pacer)

    async with client:
        await client.get_laps(1)

    assert len(rec.requests) == 5
    assert len(pacer.history) == 5


async def test_two_calls_on_one_client_never_overlap_in_the_transport():
    active = 0
    peak = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        for _ in range(5):
            await asyncio.sleep(0)
        active -= 1
        return httpx.Response(200, json=[])

    clock = FakeClock()
    client = OpenF1Client(transport=wrap_transport(handler), sleep=clock.sleep, pacer=RequestPacer(clock=clock))
    async with client:
        await asyncio.gather(client.get_laps(1), client.get_pit(1))

    assert peak == 1


async def test_two_clients_on_one_pacer_share_one_budget():
    clock = FakeClock()
    pacer = RequestPacer(clock=clock)
    rec = Recorder(data_or_token(), clock)
    a = OpenF1Client(transport=rec.transport, sleep=clock.sleep, pacer=pacer)
    b = OpenF1Client(transport=rec.transport, sleep=clock.sleep, pacer=pacer)

    async with a, b:
        await a.get_laps(1)
        await b.get_laps(1)
        await a.get_laps(1)
        await b.get_laps(1)

    assert rec.starts == [0, 0, 0, 1.25]


async def test_a_cancel_inside_the_transport_records_the_end_and_frees_the_lock():
    clock = FakeClock()
    pacer = RequestPacer(clock=clock)
    hang = True

    async def handler(request: httpx.Request) -> httpx.Response:
        if hang:
            await asyncio.Event().wait()
        return httpx.Response(200, json=[])

    client = OpenF1Client(transport=wrap_transport(handler), sleep=clock.sleep, pacer=pacer)
    async with client:
        task = asyncio.ensure_future(client.get_laps(1))
        for _ in range(5):
            await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        hang = False
        assert await client.get_laps(1) == []

    assert len(pacer.history) == 2
