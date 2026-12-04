"""The session of the feed client: ping, cancel and clean-up, reconnect rules and their bounds."""

import asyncio
import random
import time

import httpx
import pytest
from f1feed_fakes import (
    Collector,
    Conn,
    Harness,
    Raise,
    WaitFor,
    change_record,
    good_script,
    settle,
    snapshot_record,
    sse,
    wait_for_task,
)

from pitwall.f1feed.client import FeedPolicy
from pitwall.f1feed.errors import FeedDroppedError, FeedRefusedError

PING_BODY = b'{"type":6}\x1e'


@pytest.fixture
async def harness():
    async with Harness() as built:
        yield built


def assert_clean(fake, harness, label=""):
    """Check that each fake stream is closed, that only the test task runs, and that no fake sleeper is pending."""
    assert all(stream.closed for stream in fake.streams), label
    assert asyncio.all_tasks() == {asyncio.current_task()}, label
    assert harness.sleep.pending == 0, label


async def test_ping_posts_type_6_for_each_interval(harness):
    fake, client = harness.build(Conn(), ping_interval_s=3.0)
    collector = Collector(client.updates())
    await collector.next()

    for number in (2, 3, 4):
        sleeper = await harness.sleep.arrived()
        assert sleeper.delay == 3.0
        sleeper.release()
        await fake.wait_reached(f"post{number}")
        assert fake.posted[number] == PING_BODY
    await collector.stop()

    assert len(fake.posted) in (4, 5)
    assert harness.sleep.delays[:3] == [3.0, 3.0, 3.0]


async def test_ping_interval_is_10_seconds_by_default(harness):
    _, client = harness.build(Conn())
    collector = Collector(client.updates())
    await collector.next()

    sleeper = await harness.sleep.arrived()
    await collector.stop()

    assert sleeper.delay == 10.0


async def test_cancel_closes_the_stream_and_stops_the_ping_task(harness):
    fake, client = harness.build(Conn())
    collector = Collector(client.updates())
    await collector.next()
    await harness.sleep.arrived(10.0)

    await collector.stop()
    await settle()

    assert len(fake.streams) == 1
    assert_clean(fake, harness)


async def test_aclose_closes_the_stream_and_stops_the_ping_task(harness):
    fake, client = harness.build(Conn())
    events = client.updates()
    await anext(events)
    await harness.sleep.arrived(10.0)

    await events.aclose()
    await settle()

    assert len(fake.streams) == 1
    assert_clean(fake, harness)


async def cancel_point(harness, point, extra_events):
    """Run a client until the named point, and return the fake and the collector."""
    holds = {"negotiate": {"negotiate"}, "stream": {"stream"}, "handshake": {"post0"}, "ping": {"post2"}}
    changes = [sse(change_record("LapCount", {"CurrentLap": number})) for number in range(3)]
    script = good_script(*changes, WaitFor(asyncio.Event()))
    first = [Conn(negotiate_status=503)] if point == "backoff" else []
    fake, client = harness.build(*first, Conn(holds=holds.get(point, set()), script=script))
    collector = Collector(client.updates())
    if point == "events":
        for _ in range(1 + extra_events):
            await collector.next()
    elif point == "backoff":
        await harness.sleep.arrived(2.0)
    elif point == "ping":
        await collector.next()
        (await harness.sleep.arrived(10.0)).release()
        await fake.wait_reached("post2")
    else:
        await fake.wait_reached(next(iter(holds[point])))
    return fake, collector


POINTS = ("negotiate", "stream", "handshake", "events", "ping", "backoff")


@pytest.mark.parametrize("seed", range(40))
async def test_40_seeded_random_cancel_points_leave_no_task_and_no_open_stream(harness, seed):
    rng = random.Random(seed)  # noqa: S311 - a seeded generator picks the test case, and it guards no secret
    point = rng.choice(POINTS)
    fake, collector = await cancel_point(harness, point, rng.randrange(0, 3))

    await collector.stop()
    await settle()

    assert_clean(fake, harness, f"seed {seed} point {point}")


def backoff_waits(harness):
    """Return the sleep calls of the reconnect loop. The ping task also sleeps, for the 10 s ping interval."""
    return [delay for delay in harness.sleep.delays if delay != 10.0]


def second_snapshot():
    return sse({}), sse(snapshot_record({"Heartbeat": {"Utc": "second"}, "TimingData": {"Lines": {"9": {}}}}))


def second_connection():
    return Conn(script=[*second_snapshot(), WaitFor(asyncio.Event())])


async def release(harness, delay):
    """Release the next sleep call that has this delay."""
    (await harness.sleep.arrived(delay)).release()


async def test_stream_end_triggers_a_reconnect_with_a_new_snapshot(harness):
    first = Conn(script=good_script(sse(change_record("LapCount", {"CurrentLap": 1}))))
    fake, client = harness.build(first, second_connection())
    collector = Collector(client.updates())

    events = [await collector.next(), await collector.next()]
    await release(harness, 2.0)
    again = await collector.next()
    await collector.stop()

    assert [event.connection for event in events] == [1, 1]
    assert (again.kind, again.connection) == ("snapshot", 2)
    assert again.state.topics == {"Heartbeat": {"Utc": "second"}, "TimingData": {"Lines": {"9": {}}}}
    assert fake.negotiates == 2
    assert fake.streams[0].closed


async def test_type_7_close_triggers_a_reconnect(harness):
    fake, client = harness.build(Conn(script=good_script(sse({"type": 7}))), second_connection())
    collector = Collector(client.updates())

    await collector.next()
    await release(harness, 2.0)
    again = await collector.next()
    await collector.stop()

    assert again.connection == 2
    assert fake.negotiates == 2


@pytest.mark.parametrize(
    "error", [httpx.ReadTimeout("t"), httpx.ConnectError("c"), httpx.RemoteProtocolError("p"), OSError("o")]
)
async def test_read_timeout_and_transport_error_trigger_a_reconnect(harness, error):
    first = Conn(script=good_script(Raise(error)))
    fake, client = harness.build(first, second_connection())
    collector = Collector(client.updates())

    await collector.next()
    await release(harness, 2.0)
    again = await collector.next()
    await collector.stop()

    assert again.connection == 2
    assert fake.negotiates == 2


async def test_transport_error_at_negotiate_triggers_a_reconnect(harness):
    no_route = httpx.ConnectError("no route")

    def refuse():
        raise no_route

    fake, client = harness.build(Conn(on_negotiate=refuse), second_connection())
    collector = Collector(client.updates())

    await release(harness, 2.0)
    event = await collector.next()
    await collector.stop()

    assert (event.kind, event.connection) == ("snapshot", 1)
    assert fake.negotiates == 2


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
async def test_transient_status_is_retried_and_401_is_not(harness, status):
    fake, client = harness.build(Conn(negotiate_status=status), second_connection())
    collector = Collector(client.updates())

    await release(harness, 2.0)
    event = await collector.next()
    await collector.stop()

    assert event.kind == "snapshot"
    assert fake.negotiates == 2


async def test_refusal_status_is_not_retried_after_a_good_connection(harness):
    fake, client = harness.build(Conn(script=good_script()), Conn(negotiate_status=401), second_connection())
    collector = Collector(client.updates())

    await collector.next()
    await release(harness, 2.0)
    with pytest.raises(FeedRefusedError):
        await collector.next()

    assert fake.negotiates == 2


async def test_failed_ping_ends_the_connection_and_reconnects(harness):
    gate = asyncio.Event()
    first = Conn(
        script=good_script(WaitFor(gate), sse(change_record("LapCount", {"CurrentLap": 1}))),
        post_statuses=[202, 202, 500],
    )
    fake, client = harness.build(first, second_connection())
    collector = Collector(client.updates())
    await collector.next()

    await release(harness, 10.0)
    await fake.wait_reached("post2")
    await wait_for_task("_ping_loop")
    gate.set()
    await release(harness, 2.0)
    again = await collector.next()
    await collector.stop()

    assert again.connection == 2
    assert fake.negotiates == 2
    assert fake.streams[0].closed


async def test_connection_ends_after_max_pings(harness):
    gate = asyncio.Event()
    first = Conn(script=good_script(WaitFor(gate), sse(change_record("LapCount", {"CurrentLap": 1}))))
    fake, client = harness.build(first, second_connection(), max_pings=2)
    collector = Collector(client.updates())
    await collector.next()

    await release(harness, 10.0)
    await fake.wait_reached("post2")
    await release(harness, 10.0)
    await fake.wait_reached("post3")
    await wait_for_task("_ping_loop")
    gate.set()
    await release(harness, 2.0)
    again = await collector.next()
    await collector.stop()

    assert fake.posted[2:4] == [PING_BODY, PING_BODY]
    assert again.connection == 2
    assert fake.negotiates == 2


async def test_backoff_waits_are_2_4_8_16_then_dropped_error(harness):
    fake, client = harness.build(*[Conn(negotiate_status=503) for _ in range(6)])
    collector = Collector(client.updates())

    for delay in (2.0, 4.0, 8.0, 16.0):
        await release(harness, delay)
    with pytest.raises(FeedDroppedError) as caught:
        await collector.next()

    assert caught.value.attempts == 5
    assert fake.negotiates == 5
    assert harness.sleep.delays == [2.0, 4.0, 8.0, 16.0]


async def test_backoff_waits_stop_growing_at_the_cap(harness):
    fake, client = harness.build(*[Conn(negotiate_status=503) for _ in range(6)], max_attempts=5, backoff_cap_s=5.0)
    collector = Collector(client.updates())

    for delay in (2.0, 4.0, 5.0, 5.0):
        await release(harness, delay)
    with pytest.raises(FeedDroppedError):
        await collector.next()

    assert harness.sleep.delays == [2.0, 4.0, 5.0, 5.0]
    assert fake.negotiates == 5


async def test_attempt_count_resets_after_a_healthy_connection(harness):
    gate = asyncio.Event()
    failing = [Conn(negotiate_status=503) for _ in range(2)]
    good = Conn(script=good_script(WaitFor(gate)))
    after = [Conn(negotiate_status=503) for _ in range(3)]
    fake, client = harness.build(*failing, good, *after, max_attempts=3)
    collector = Collector(client.updates())

    await release(harness, 2.0)
    await release(harness, 4.0)
    snapshot = await collector.next()
    # The connection stays open for the whole healthy_after_s (60 s by default) after its snapshot, then it ends.
    harness.clock.now += 60.0
    gate.set()
    for delay in (2.0, 2.0, 4.0):
        await release(harness, delay)
    with pytest.raises(FeedDroppedError) as caught:
        await collector.next()

    assert snapshot.connection == 1
    assert caught.value.attempts == 3
    assert fake.negotiates == 6


@pytest.mark.parametrize(("open_for", "healthy"), [(59.9, False), (60.0, True), (3600.0, True)])
async def test_a_connection_is_healthy_when_it_stays_open_for_healthy_after_s_after_its_snapshot(
    harness, open_for, healthy
):
    gate = asyncio.Event()
    first = Conn(script=good_script(WaitFor(gate)))
    fake, client = harness.build(first, second_connection(), max_attempts=1)
    collector = Collector(client.updates())

    await collector.next()
    harness.clock.now += open_for
    gate.set()
    if healthy:
        await release(harness, 2.0)
        again = await collector.next()
        await collector.stop()
        assert again.connection == 2
        assert fake.negotiates == 2
    else:
        with pytest.raises(FeedDroppedError) as caught:
            await collector.next()
        assert caught.value.attempts == 1
        assert fake.negotiates == 1
        assert backoff_waits(harness) == []


async def test_the_healthy_time_counts_from_the_snapshot_and_not_from_the_connection_start(harness):
    gate = asyncio.Event()
    started_late = Conn(script=[WaitFor(gate), *good_script()])
    _, client = harness.build(started_late, max_attempts=1, healthy_after_s=30.0)
    collector = Collector(client.updates())

    harness.clock.now += 3600.0
    gate.set()
    await collector.next()
    with pytest.raises(FeedDroppedError):
        await collector.next()


async def test_short_snapshot_connections_count_as_failures(harness):
    # The flapping server of the adversary probe: a snapshot, then a close at once, on every connection.
    fake, client = harness.build(*[Conn(script=good_script()) for _ in range(8)])
    collector = Collector(client.updates())

    snapshots = []
    for delay in (2.0, 4.0, 8.0, 16.0):
        snapshots.append(await collector.next())
        await release(harness, delay)
    snapshots.append(await collector.next())
    with pytest.raises(FeedDroppedError) as caught:
        await collector.next()

    assert [snapshot.connection for snapshot in snapshots] == [1, 2, 3, 4, 5]
    assert caught.value.attempts == 5
    assert fake.negotiates == 5
    assert harness.sleep.delays == [2.0, 4.0, 8.0, 16.0]


async def test_a_healthy_connection_waits_the_backoff_base_and_restarts_the_outage_deadline(harness):
    gate = asyncio.Event()
    healthy = Conn(script=good_script(WaitFor(gate)))
    fake, client = harness.build(healthy, *[Conn(negotiate_status=503) for _ in range(6)])
    collector = Collector(client.updates())

    await collector.next()
    harness.clock.now += 500.0
    gate.set()
    # The deadline of the first pass (120 s) is long over, but the healthy connection restarted it.
    await release(harness, 2.0)
    await release(harness, 2.0)
    await release(harness, 4.0)
    await release(harness, 8.0)
    await release(harness, 16.0)
    with pytest.raises(FeedDroppedError):
        await collector.next()

    assert fake.negotiates == 6
    assert backoff_waits(harness) == [2.0, 2.0, 4.0, 8.0, 16.0]


async def test_connections_stop_at_max_connections(harness):
    gates = [asyncio.Event() for _ in range(3)]
    conns = [Conn(script=good_script(WaitFor(gate))) for gate in gates]
    fake, client = harness.build(*conns, Conn(script=good_script()), max_connections=3)
    collector = Collector(client.updates())

    for number, gate in enumerate(gates, start=1):
        snapshot = await collector.next()
        harness.clock.now += 60.0
        gate.set()
        assert snapshot.connection == number
        if number < 3:
            await release(harness, 2.0)
    with pytest.raises(FeedDroppedError) as caught:
        await collector.next()

    assert caught.value.attempts == 0
    assert fake.negotiates == 3
    assert backoff_waits(harness) == [2.0, 2.0]


@pytest.mark.parametrize(("advance", "delays", "negotiates"), [(50.0, [2.0, 4.0], 3), (59.0, [2.0], 2), (130.0, [], 1)])
async def test_outage_timeout_stops_before_max_attempts(harness, advance, delays, negotiates):
    def pass_time():
        harness.clock.now += advance

    fake, client = harness.build(*[Conn(negotiate_status=503, on_negotiate=pass_time) for _ in range(6)])
    collector = Collector(client.updates())

    for delay in delays:
        await release(harness, delay)
    with pytest.raises(FeedDroppedError) as caught:
        await collector.next()

    assert caught.value.attempts == negotiates
    assert harness.sleep.delays == delays
    assert fake.negotiates == negotiates


async def test_dropped_error_text_holds_the_attempt_count_and_no_internals(harness):
    _, client = harness.build(*[Conn(negotiate_status=503) for _ in range(5)], max_attempts=1)
    collector = Collector(client.updates())

    with pytest.raises(FeedDroppedError) as caught:
        await collector.next()

    text = str(caught.value)
    assert "1 times" in text
    for internal in ("503", "http", "livetiming", "Traceback", "negotiate"):
        assert internal not in text
    assert caught.value.__cause__ is None


async def test_ping_that_raises_a_transport_error_ends_the_connection_and_reconnects(harness):
    gate = asyncio.Event()
    script = good_script(WaitFor(gate), sse(change_record("LapCount", {"CurrentLap": 1})))
    first = Conn(script=script, post_errors={2: httpx.ConnectError("no route")})
    fake, client = harness.build(first, second_connection())
    collector = Collector(client.updates())
    await collector.next()

    await release(harness, 10.0)
    await fake.wait_reached("post2")
    await wait_for_task("_ping_loop")
    gate.set()
    await release(harness, 2.0)
    again = await collector.next()
    await collector.stop()

    assert again.connection == 2


# The checkpoint at which the fake never answers: the negotiate, the handshake POST and the Subscribe POST.
HELD_BEFORE_THE_STREAM_RUNS = ["negotiate", "post0", "post1"]


@pytest.mark.parametrize("held", HELD_BEFORE_THE_STREAM_RUNS)
async def test_slow_answer_fails_after_the_deadline(harness, held):
    fake, client = harness.build(Conn(holds={held}), second_connection(), answer_deadline_s=0.05)
    collector = Collector(client.updates())
    started = time.monotonic()

    await release(harness, 2.0)
    again = await collector.next()
    await collector.stop()

    # The fake answer never ends, so only the deadline can end the wait. The deadline is 0.05 s.
    assert time.monotonic() - started < 1.0
    assert (again.kind, again.connection) == ("snapshot", 1)
    assert fake.negotiates == 2
    assert fake.reached(held).is_set()


async def test_slow_ping_answer_fails_after_the_deadline_and_reconnects(harness):
    gate = asyncio.Event()
    first = Conn(script=good_script(WaitFor(gate), sse(change_record("LapCount", {"CurrentLap": 1}))), holds={"post2"})
    fake, client = harness.build(first, second_connection(), answer_deadline_s=0.05)
    collector = Collector(client.updates())
    await collector.next()
    started = time.monotonic()

    await release(harness, 10.0)
    await fake.wait_reached("post2")
    await wait_for_task("_ping_loop")
    gate.set()
    await release(harness, 2.0)
    again = await collector.next()
    await collector.stop()

    assert time.monotonic() - started < 1.0
    assert again.connection == 2
    assert fake.negotiates == 2
    assert fake.streams[0].closed


async def test_answer_deadline_is_30_seconds_by_default():
    assert FeedPolicy().answer_deadline_s == 30.0
