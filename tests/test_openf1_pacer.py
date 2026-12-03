import asyncio
import time

import pytest

from pitwall.openf1.pacer import (
    PACE_MARGIN_S,
    REQUEST_LIMIT_PER_MINUTE,
    REQUEST_LIMIT_PER_SECOND,
    RequestPacer,
)


def _passes(pacer: RequestPacer, count: int, now: float = 0.0) -> list[float]:
    starts = []
    for _ in range(count):
        start = pacer.next_start(now)
        pacer.record_end(start)
        starts.append(start)
    return starts


def test_limits_are_the_researched_values():
    assert REQUEST_LIMIT_PER_SECOND == 3
    assert REQUEST_LIMIT_PER_MINUTE == 30
    assert PACE_MARGIN_S == 0.25


def test_default_clock_is_time_monotonic():
    assert RequestPacer().clock is time.monotonic


def test_empty_history_starts_now():
    assert RequestPacer().next_start(0) == 0


def test_first_three_passes_start_together_and_the_fourth_waits():
    assert _passes(RequestPacer(), 4) == [0, 0, 0, 1.25]


def test_passes_five_and_six_wait_for_the_same_margin():
    assert _passes(RequestPacer(), 6) == [0, 0, 0, 1.25, 1.25, 1.25]


def test_thirty_first_pass_waits_a_minute_and_a_margin():
    pacer = RequestPacer()
    _passes(pacer, 30)

    assert pacer.next_start(0) == 60.25


def test_a_later_now_than_every_bound_is_returned():
    pacer = RequestPacer()
    _passes(pacer, 30)

    assert pacer.next_start(500.0) == 500.0


def test_next_start_follows_the_last_three_end_times():
    pacer = RequestPacer()
    for end in (0.5, 1.0, 1.5):
        pacer.record_end(end)

    assert pacer.next_start(1.5) == 1.75


def test_next_start_changes_nothing():
    pacer = RequestPacer()
    pacer.record_end(2.0)

    pacer.next_start(0.0)

    assert pacer.history == (2.0,)


def test_history_is_a_tuple_oldest_first_and_capped_at_thirty():
    pacer = RequestPacer()
    for end in range(100):
        pacer.record_end(float(end))

    assert isinstance(pacer.history, tuple)
    assert len(pacer.history) == 30
    assert pacer.history[0] == 70.0
    assert pacer.history[-1] == 99.0


def test_history_never_holds_more_than_thirty_after_a_hundred_passes():
    pacer = RequestPacer()
    _passes(pacer, 100)

    assert len(pacer.history) == 30


def test_slot_records_the_end_and_frees_the_lock_after_an_error():
    pacer = RequestPacer(clock=lambda: 7.0)

    async def go():
        async def sleep(_s: float) -> None:
            return None

        with pytest.raises(RuntimeError):
            async with pacer.slot(sleep):
                raise RuntimeError("boom")
        async with pacer.slot(sleep):
            pass

    asyncio.run(go())

    assert pacer.history == (7.0, 7.0)


def test_slot_cancelled_during_the_wait_records_nothing_and_frees_the_lock():
    pacer = RequestPacer(clock=lambda: 0.0)
    for _ in range(3):
        pacer.record_end(0.0)

    async def go():
        async def hang(_s: float) -> None:
            await asyncio.Event().wait()

        async def never_waits(_s: float) -> None:
            return None

        async def use():
            async with pacer.slot(hang):
                pass

        task = asyncio.ensure_future(use())
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        async with pacer.slot(never_waits):
            pass

    asyncio.run(go())

    assert len(pacer.history) == 4
