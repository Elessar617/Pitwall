"""Restart after a bad record, stop after a fatal error, and check the policy values (SPEC 23, criteria 18 to 20)."""

import asyncio
import dataclasses
from typing import Any

import httpx
import pytest
from f1feed_fakes import Conn, Drop, Raise, WaitFor, change_record, good_script, snapshot_record, sse
from feed_live_fakes import TickPump, drain, fixture_script, fixture_snapshot_state, make_rig

from pitwall.f1feed import FeedDroppedError, FeedPolicy, FeedProtocolError, FeedRefusedError, FeedTooLargeError
from pitwall.f1feed.errors import BAD_TIMESTAMP
from pitwall.feedsource import notices
from pitwall.feedsource.mapping import snapshot_events
from pitwall.feedsource.source import FeedOptions, FeedSource, RestartPolicy

HEALTHY_S = 300.0
PING_S = 10.0


def _bad_change():
    """A change record with a time stamp that the client cannot read, so updates() raises FeedProtocolError."""
    return sse(change_record("WeatherData", {"AirTemp": "20"}, "not a time"))


def _waits(rig):
    """The restart waits: every wait of the manual sleep except the pings of the client."""
    return [delay for delay in rig.sleep.delays if delay != PING_S]


async def _crash_after_healthy_run(rig, pump, gate, wait_s):
    """Read the snapshot, let the connection run 300 s, break it, and release the restart wait."""
    await pump.next()
    rig.clock.now += HEALTHY_S
    gate.set()
    (await rig.sleep.arrived(wait_s)).release()


async def test_protocol_error_restarts_with_a_new_snapshot_and_a_notice():
    first = Conn(script=good_script(_bad_change()))
    second = Conn(conn_id="id-2", script=fixture_script(WaitFor(asyncio.Event())))
    rig = make_rig(first, second)
    pump = TickPump(rig.source)

    await pump.next()
    (await rig.sleep.arrived(2.0)).release()
    tick = await pump.next()

    expected = tuple(snapshot_events(fixture_snapshot_state(), rig.now()))
    assert tick.events == expected
    assert tick.index == 1
    assert (rig.source.generation, rig.source.restarts) == (1, 1)
    assert rig.source.restart_notices == [notices.RESTARTING.format(n=1, m=3)]
    assert rig.source.stop is None
    assert rig.fake.negotiates == 2
    await pump.stop()


BAD_STAMPS = [
    "9999-12-31T23:59:59-05:00",
    "0001-01-01T00:00:00+05:00",
    "1949-12-31T23:59:59Z",
    "2101-01-01T00:00:00Z",
]


def _stamped_change(stamp):
    return sse(change_record("WeatherData", {"AirTemp": "20"}, stamp))


@pytest.mark.parametrize("stamp", BAD_STAMPS)
async def test_a_change_stamp_out_of_range_restarts_with_a_new_snapshot(stamp):
    first = Conn(script=good_script(_stamped_change(stamp)))
    second = Conn(conn_id="id-2", script=fixture_script(WaitFor(asyncio.Event())))
    rig = make_rig(first, second)
    pump = TickPump(rig.source)

    await pump.next()
    (await rig.sleep.arrived(2.0)).release()
    tick = await pump.next()

    assert tick.events == tuple(snapshot_events(fixture_snapshot_state(), rig.now()))
    assert (rig.source.generation, rig.source.restarts) == (1, 1)
    assert rig.source.restart_notices == [notices.RESTARTING.format(n=1, m=3)]
    assert rig.source.stop is None
    assert rig.fake.negotiates == 2
    await pump.stop()


async def test_a_bad_change_stamp_raises_the_bad_timestamp_error_with_no_context(monkeypatch):
    rig = make_rig(Conn(script=good_script(_stamped_change(BAD_STAMPS[0]))))
    seen = []
    original = rig.source._restart_after

    async def spy(exc):
        seen.append(exc)
        return await original(exc)

    monkeypatch.setattr(rig.source, "_restart_after", spy)
    pump = TickPump(rig.source)

    await pump.next()
    (await rig.sleep.arrived(2.0)).release()
    await pump.stop()

    assert [str(exc) for exc in seen] == [str(FeedProtocolError(BAD_TIMESTAMP))]
    assert seen[0].__context__ is None
    assert seen[0].__cause__ is None


async def test_a_client_reconnect_clears_the_restart_notice():
    first = Conn(script=good_script(_bad_change()))
    second = Conn(conn_id="id-2", script=good_script(Drop()))
    third = Conn(conn_id="id-3", script=good_script(WaitFor(asyncio.Event())))
    rig = make_rig(first, second, third)
    pump = TickPump(rig.source)

    await pump.next()
    (await rig.sleep.arrived(2.0)).release()
    await pump.next()
    assert rig.source.restart_notices == [notices.RESTARTING.format(n=1, m=3)]
    (await rig.sleep.arrived(2.0)).release()
    await pump.next()

    assert rig.fake.negotiates == 3
    assert (rig.source.generation, rig.source.restarts) == (2, 1)
    # A reconnect of the client is no restart of the source, so it adds no restart text.
    assert len(rig.source.restart_notices) == 1
    await pump.stop()


async def test_restart_waits_are_2_4_8_then_stop():
    rig = make_rig(*[Conn(conn_id=f"id-{n}", script=good_script(_bad_change())) for n in range(4)])
    pump = TickPump(rig.source)

    for wait in (2.0, 4.0, 8.0):
        await pump.next()
        (await rig.sleep.arrived(wait)).release()
    await pump.next()
    await pump.finished()

    assert _waits(rig) == [2.0, 4.0, 8.0]
    assert rig.source.stop == notices.STOP_PROTOCOL
    assert rig.source.restarts == 3
    assert rig.fake.negotiates == 4
    assert pump.queue.empty()


async def test_a_healthy_connection_resets_the_restart_count():
    gates = [asyncio.Event() for _ in range(5)]
    conns = [Conn(conn_id=f"id-{n}", script=good_script(WaitFor(gate), _bad_change())) for n, gate in enumerate(gates)]
    rig = make_rig(*conns)
    pump = TickPump(rig.source)

    for gate in gates[:4]:
        await _crash_after_healthy_run(rig, pump, gate, 2.0)
    await pump.next()

    assert rig.source.restarts == 4
    assert rig.source.stop is None
    assert _waits(rig) == [2.0, 2.0, 2.0, 2.0]
    await pump.stop()


async def test_restarts_stop_at_20_in_one_call():
    gates = [asyncio.Event() for _ in range(21)]
    conns = [Conn(conn_id=f"id-{n}", script=good_script(WaitFor(gate), _bad_change())) for n, gate in enumerate(gates)]
    rig = make_rig(*conns)
    pump = TickPump(rig.source)

    for gate in gates[:20]:
        await _crash_after_healthy_run(rig, pump, gate, 2.0)
    await pump.next()
    rig.clock.now += HEALTHY_S
    gates[20].set()
    await pump.finished()

    assert rig.source.restarts == 20
    assert rig.source.stop == notices.STOP_PROTOCOL
    assert rig.fake.negotiates == 21


async def test_restart_notices_stay_within_the_policy_total():
    gates = [asyncio.Event() for _ in range(21)]
    conns = [Conn(conn_id=f"id-{n}", script=good_script(WaitFor(gate), _bad_change())) for n, gate in enumerate(gates)]
    rig = make_rig(*conns)
    pump = TickPump(rig.source)

    for gate in gates[:20]:
        await _crash_after_healthy_run(rig, pump, gate, 2.0)
    await pump.next()
    rig.clock.now += HEALTHY_S
    gates[20].set()
    await pump.finished()

    assert len(rig.source.restart_notices) <= RestartPolicy().max_total == 20
    assert rig.source.restart_notices == [notices.RESTARTING.format(n=1, m=3)] * 20


@pytest.mark.parametrize("status", [401, 403, 404])
async def test_refusal_stops_with_the_fixed_text_and_no_second_request(status):
    rig = make_rig(Conn(negotiate_status=status))

    ticks, error = await drain(rig.source)

    assert (ticks, error) == ([], None)
    assert rig.source.stop == notices.notice_for(FeedRefusedError(status))
    assert len(rig.fake.requests) == 1
    assert rig.source.restarts == 0
    assert rig.sleep.delays == []


async def test_too_large_and_dropped_stop_with_their_texts():
    big = Conn(negotiate_body=b"x" * 20_000)
    large_rig = make_rig(big)
    dropped_rig = make_rig(Conn(script=good_script()), max_connections=1)

    large_ticks, large_error = await drain(large_rig.source)
    dropped_ticks, dropped_error = await drain(dropped_rig.source)

    assert (large_ticks, large_error) == ([], None)
    assert large_rig.source.stop == notices.notice_for(FeedTooLargeError())
    assert (len(dropped_ticks), dropped_error) == (1, None)
    assert dropped_rig.source.stop == notices.notice_for(FeedDroppedError(0))
    assert large_rig.source.restarts == dropped_rig.source.restarts == 0
    assert large_rig.transport.closed == dropped_rig.transport.closed == 1


async def test_unknown_exception_passes_through():
    rig = make_rig(Conn(script=good_script(Raise(RuntimeError("boom")))))

    with pytest.raises(RuntimeError, match="boom"):
        await drain(rig.source)

    assert rig.source.stop is None
    assert rig.transport.closed == 1


def test_options_reject_bad_values():
    rejected: list[dict[str, Any]] = [
        {"max_in_a_row": 0},
        {"max_in_a_row": True},
        {"max_in_a_row": 1.5},
        {"max_total": 0},
        {"max_total": -1},
        {"backoff_base_s": 0},
        {"backoff_base_s": float("nan")},
        {"backoff_base_s": float("inf")},
        {"backoff_base_s": True},
        {"backoff_cap_s": -1.0},
        {"backoff_cap_s": float("inf")},
        {"healthy_after_s": 0},
        {"healthy_after_s": float("nan")},
        {"backoff_base_s": 9.0, "backoff_cap_s": 8.0},
    ]
    for fields in rejected:
        with pytest.raises(ValueError, match="RestartPolicy"):
            RestartPolicy(**fields)
    bad_options: list[dict[str, Any]] = [{"policy": "x"}, {"restart": object()}, {"sleep": None}, {"monotonic": 3}]
    for fields in bad_options:
        with pytest.raises(ValueError, match="FeedOptions"):
            FeedOptions(**fields)
    assert RestartPolicy() == RestartPolicy(3, 20, 2.0, 8.0, 300.0)
    assert dataclasses.is_dataclass(FeedOptions(transport=httpx.MockTransport(lambda r: httpx.Response(200))))
    assert FeedOptions().policy == FeedPolicy()


def _pit_snapshot(pits, key=100):
    """Return a snapshot record for one car with the pit count `pits`. A `key` of None leaves out the session key."""
    result = {
        "Heartbeat": {"Utc": "2026-12-04T13:45:03Z"},
        "SessionInfo": {"Type": "Race"} if key is None else {"Key": key, "Type": "Race"},
        "TimingData": {"Lines": {"5": {"Position": "3", "NumberOfLaps": 7, "NumberOfPitStops": pits}}},
    }
    return sse(snapshot_record(result))


def _pit_change(pits, stamp="2026-12-04T13:45:10Z"):
    return sse(change_record("TimingData", {"Lines": {"5": {"NumberOfPitStops": pits}}}, stamp))


def _pit_count(tick):
    return sum(1 for event in tick.events if event.kind == "pit")


async def _pit_events_after_restart(second_snapshot):
    """Run stops 2 then 1, restart once, then read the second snapshot and a change that names 2 again.

    Return the count of pit events of the first connection and of the change after the restart.
    """
    script = [sse({}), _pit_snapshot(0), _pit_change(2), _pit_change(1, "2026-12-04T13:45:20Z"), _bad_change()]
    after = [sse({}), second_snapshot, _pit_change(2, "2026-12-04T13:46:00Z"), WaitFor(asyncio.Event())]
    rig = make_rig(Conn(script=script), Conn(conn_id="id-2", script=after))
    pump = TickPump(rig.source)
    first = [_pit_count(await pump.next()) for _ in range(3)]
    (await rig.sleep.arrived(2.0)).release()
    await pump.next()
    later = _pit_count(await pump.next())
    await pump.stop()
    return first, later


async def test_a_restart_with_a_lower_count_gives_no_second_event_for_the_same_stop():
    first, later = await _pit_events_after_restart(_pit_snapshot(1))

    assert first == [0, 2, 0]
    assert later == 0


@pytest.mark.parametrize("key", [101, None], ids=["a different key", "a missing key"])
async def test_a_snapshot_of_a_new_or_unknown_session_starts_a_new_book(key):
    first, later = await _pit_events_after_restart(_pit_snapshot(1, key))

    assert first == [0, 2, 0]
    assert later == 1


def test_the_source_has_no_notice_field():
    assert not hasattr(FeedSource(), "notice")
