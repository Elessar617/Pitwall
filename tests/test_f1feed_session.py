"""The session of the feed client: ping, cancel and clean-up, reconnect rules and their bounds."""

import asyncio
import random

import pytest
from f1feed_fakes import Collector, Conn, Harness, WaitFor, change_record, good_script, settle, sse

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
    fake, client = harness.build(Conn(holds=holds.get(point, set()), script=script))
    collector = Collector(client.updates())
    if point == "events":
        for _ in range(1 + extra_events):
            await collector.next()
    elif point == "ping":
        await collector.next()
        (await harness.sleep.arrived(10.0)).release()
        await fake.wait_reached("post2")
    else:
        await fake.wait_reached(next(iter(holds[point])))
    return fake, collector


POINTS = ("negotiate", "stream", "handshake", "events", "ping")


@pytest.mark.parametrize("seed", range(40))
async def test_40_seeded_random_cancel_points_leave_no_task_and_no_open_stream(harness, seed):
    rng = random.Random(seed)  # noqa: S311 - a seeded generator picks the test case, and it guards no secret
    point = rng.choice(POINTS)
    fake, collector = await cancel_point(harness, point, rng.randrange(0, 3))

    await collector.stop()
    await settle()

    assert_clean(fake, harness, f"seed {seed} point {point}")
