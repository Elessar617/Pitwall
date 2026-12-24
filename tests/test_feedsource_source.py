"""FeedSource as a TickSource on the free feed (SPEC 23, criteria 14 to 17)."""

import asyncio
import contextlib
import inspect
from datetime import UTC, datetime, timedelta

import pytest
from f1feed_fakes import (
    GUARD_S,
    Conn,
    FakeClock,
    FakeFeed,
    ManualSleep,
    WaitFor,
    change_record,
    good_script,
    settle,
    sse,
    stream_is_closed_and_no_task_remains,
)
from feed_live_fakes import (
    NOW0,
    TickPump,
    drain,
    edited_snapshot_script,
    fixture_records,
    fixture_script,
    fixture_snapshot_state,
    make_rig,
    take,
)

from pitwall.f1feed.merge import apply_change
from pitwall.feedsource import notices
from pitwall.feedsource.mapping import snapshot_events
from pitwall.feedsource.source import FeedOptions, FeedSource
from pitwall.openf1.replay import TickSource
from pitwall.screens.live_timing import fold_events

HEARTBEAT = datetime(2026, 12, 4, 13, 45, 3, 758734, tzinfo=UTC)
NOR_STINTS = [(1, "MEDIUM", 1, 7, 0), (2, "SOFT", 8, 10, 0), (3, "SOFT", 11, 16, 3)]
HAM_STINTS = [(1, "MEDIUM", 1, 4, 0), (2, "MEDIUM", 5, 7, 4), (3, "SOFT", 8, 13, 0), (4, "SOFT", 14, 14, 6)]


def _pins(stints, number):
    return [
        (s.stint_number, s.compound, s.lap_start, s.lap_end, s.tyre_age_at_start)
        for s in stints
        if s.driver_number == number
    ]


async def _next(ticks):
    async with asyncio.timeout(GUARD_S):
        return await anext(ticks)


def test_feed_source_is_a_tick_source():
    rig = make_rig(Conn())

    assert isinstance(rig.source, TickSource)


async def test_first_tick_holds_the_snapshot_events_and_exposes_drivers_and_stints():
    rig = make_rig(Conn(script=fixture_script(WaitFor(asyncio.Event()))))

    (tick,) = await take(rig.source, 1)

    source = rig.source
    assert (tick.index, tick.playhead) == (0, HEARTBEAT)
    assert tick.events == tuple(snapshot_events(fixture_snapshot_state(), NOW0))
    assert isinstance(source.drivers, tuple)
    assert isinstance(source.stints, tuple)
    assert len(source.drivers) == 22
    assert _pins(source.stints, 1) == NOR_STINTS
    assert _pins(source.stints, 44) == HAM_STINTS
    assert (source.session_name, source.session_type) == ("Practice 2", "Practice")
    assert (source.data_head, source.generation, source.restarts, source.stop) == (HEARTBEAT, 0, 0, None)


async def test_a_snapshot_sets_the_data_head_to_the_heartbeat():
    rig = make_rig(Conn(script=fixture_script(WaitFor(asyncio.Event()))))

    await take(rig.source, 1)

    data_head = rig.source.data_head
    assert data_head is not None
    assert data_head == HEARTBEAT
    assert "data to 13:45:03 UTC" in notices.data_status(data_head, 0.0)


async def test_the_source_folds_white_space_in_the_session_name():
    def edit(result):
        result["SessionInfo"]["Name"] = "Practice\n2"
        result["SessionInfo"]["Type"] = "Prac\ttice"

    rig = make_rig(Conn(script=edited_snapshot_script(edit, WaitFor(asyncio.Event()))))

    await take(rig.source, 1)

    assert (rig.source.session_name, rig.source.session_type) == ("Practice 2", "Prac tice")


async def test_a_padded_session_name_is_kept():
    def edit(result):
        result["SessionInfo"]["Name"] = " " * 128 + "Race"
        result["SessionInfo"]["Type"] = "\x00" * 128 + "Race"

    rig = make_rig(Conn(script=edited_snapshot_script(edit, WaitFor(asyncio.Event()))))

    await take(rig.source, 1)

    assert (rig.source.session_name, rig.source.session_type) == ("Race", "Race")


def _edit_heartbeat(utc):
    def edit(result):
        if utc is MISSING:
            del result["Heartbeat"]
        else:
            result["Heartbeat"]["Utc"] = utc

    return edit


MISSING = object()


@pytest.mark.parametrize("utc", ["x", MISSING, "9999-12-31T23:00:00-05:00"], ids=["text", "missing", "date-limit"])
async def test_a_bad_or_missing_heartbeat_falls_back_to_now(utc):
    rig = make_rig(Conn(script=edited_snapshot_script(_edit_heartbeat(utc), WaitFor(asyncio.Event()))))

    await take(rig.source, 1)

    assert rig.source.data_head == NOW0


@pytest.mark.parametrize(
    ("utc", "expected"),
    [
        ("2100-12-31T23:00:00-05:00", NOW0),
        ("1950-01-01T00:00:00+14:00", NOW0),
        ("2100-12-31T18:00:00-05:00", datetime(2100, 12, 31, 23, tzinfo=UTC)),
    ],
)
async def test_a_heartbeat_outside_the_model_years_falls_back_to_now(utc, expected):
    rig = make_rig(Conn(script=edited_snapshot_script(_edit_heartbeat(utc), WaitFor(asyncio.Event()))))

    await take(rig.source, 1)

    assert rig.source.data_head == expected


async def test_a_naive_heartbeat_counts_as_utc():
    rig = make_rig(
        Conn(script=edited_snapshot_script(_edit_heartbeat("2026-12-04T13:45:03"), WaitFor(asyncio.Event())))
    )

    await take(rig.source, 1)

    assert rig.source.data_head == datetime(2026, 12, 4, 13, 45, 3, tzinfo=UTC)


async def test_each_feed_event_gives_one_tick_with_the_event_time():
    script = good_script(
        sse(change_record("WeatherData", {"AirTemp": "20"}, "2026-12-04T13:45:05.11Z")),
        sse(change_record("WeatherData", {"AirTemp": "21"}, "2026-12-04T13:45:06Z")),
        WaitFor(asyncio.Event()),
    )
    rig = make_rig(Conn(script=script))

    ticks = await take(rig.source, 3)

    assert [t.index for t in ticks] == [0, 1, 2]
    assert ticks[0].playhead == NOW0
    assert ticks[1].playhead == datetime(2026, 12, 4, 13, 45, 5, 110_000, tzinfo=UTC)
    assert ticks[2].playhead == datetime(2026, 12, 4, 13, 45, 6, tzinfo=UTC)
    assert rig.source.data_head == ticks[2].playhead


async def test_a_change_stamp_with_an_offset_becomes_utc():
    script = [*fixture_script()[:2], sse(change_record("WeatherData", {"AirTemp": "20"}, "2026-12-04T17:45:05+04:00"))]
    rig = make_rig(Conn(script=[*script, WaitFor(asyncio.Event())]))

    ticks = await take(rig.source, 2)

    expected = datetime(2026, 12, 4, 13, 45, 5, tzinfo=UTC)
    assert ticks[1].playhead == expected
    assert ticks[1].playhead.tzinfo is UTC
    head = rig.source.data_head
    assert head == expected
    assert head is not None
    assert head.tzinfo is UTC


async def test_a_heartbeat_change_gives_a_tick_with_no_events():
    stamp = "2026-12-04T13:45:17.6Z"
    script = [*fixture_script()[:2], sse(change_record("Heartbeat", {"Utc": "x"}, stamp)), WaitFor(asyncio.Event())]
    rig = make_rig(Conn(script=script))

    ticks = await take(rig.source, 2)

    assert ticks[1].events == ()
    assert ticks[1].index == 1


async def test_a_client_reconnect_gives_a_new_snapshot_and_a_new_generation():
    first = Conn(script=good_script())
    second = Conn(conn_id="id-2", script=good_script(WaitFor(asyncio.Event())))
    rig = make_rig(first, second)
    pump = TickPump(rig.source)

    await pump.next()
    assert rig.source.generation == 0
    (await rig.sleep.arrived(2.0)).release()
    again = await pump.next()

    assert again.index == 1
    assert rig.source.generation == 1
    assert rig.source.restarts == 0
    await pump.stop()


@pytest.mark.parametrize("where", ["negotiate", "stream", "post"])
async def test_a_cookie_outside_ascii_costs_one_connection_and_no_more(where):
    # A request can hold ASCII cookies only, so connection 1 cannot send this cookie back. Connection 2 must not hold it.
    cookie = [(b"set-cookie", b"AWSALB=\xe9; Path=/")]
    first = {
        "negotiate": Conn(negotiate_headers=cookie),
        "stream": Conn(stream_headers=cookie),
        "post": Conn(post_headers=cookie),
    }[where]
    second = Conn(conn_id="id-2", script=good_script(WaitFor(asyncio.Event())))
    rig = make_rig(first, second)
    pump = TickPump(rig.source)

    (await rig.sleep.arrived(2.0)).release()
    await pump.next()

    assert rig.fake.negotiates == 2
    assert rig.source.stop is None
    await pump.stop()


async def test_replaying_the_practice_fixture_gives_the_pinned_tower():
    rig = make_rig(Conn(script=fixture_script(WaitFor(asyncio.Event()))))
    changes = sum(1 for r in fixture_records() if r.get("type") == 1)

    ticks = await take(rig.source, 1 + changes)

    state = fixture_snapshot_state()
    for record in fixture_records():
        if record.get("type") == 1:
            topic, change, _ = record["arguments"]
            state = apply_change(state, topic, change)
    expected = {int(k): int(v["Position"]) for k, v in state.topics["TimingData"]["Lines"].items()}
    first = fold_events(ticks[0].events)[0]
    assert (first[1], first[3], first[63], first[18]) == (1, 2, 3, 22)
    folded = None
    for tick in ticks:
        folded = fold_events(tick.events, folded)
    assert folded is not None
    assert len(folded[0]) == 22
    assert folded[0] == expected
    assert len(ticks) == 1 + changes


async def test_feed_source_closes_its_client_when_ticks_end():
    rig = make_rig(Conn(script=good_script()), max_connections=1)

    await drain(rig.source)

    assert rig.transport.closed == 1
    assert all(stream.closed for stream in rig.fake.streams)


async def test_cancel_closes_the_client_and_leaves_no_task():
    rig = make_rig(Conn(script=good_script(WaitFor(asyncio.Event()))))
    arrived = asyncio.Event()

    async def consume():
        async with contextlib.aclosing(rig.source.ticks()) as ticks:
            async for _ in ticks:
                arrived.set()

    task = asyncio.create_task(consume())
    async with asyncio.timeout(GUARD_S):
        await arrived.wait()
    task.cancel()
    await asyncio.wait({task})
    await settle()

    assert task.cancelled()
    assert rig.transport.closed == 1
    assert stream_is_closed_and_no_task_remains(rig.fake, rig.sleep)


async def test_aclose_closes_the_client():
    rig = make_rig(Conn(script=good_script(WaitFor(asyncio.Event()))))
    ticks = rig.source.ticks()
    await _next(ticks)

    await ticks.aclose()

    assert rig.transport.closed == 1
    assert all(stream.closed for stream in rig.fake.streams)


async def test_feed_source_takes_no_client_and_sends_no_login_header():
    rig = make_rig(Conn(script=good_script(WaitFor(asyncio.Event()))))

    await take(rig.source, 1)

    assert list(inspect.signature(FeedSource).parameters) == ["options", "now"]
    assert rig.fake.requests
    for request in rig.fake.requests:
        assert "authorization" not in request.headers
        assert "cookie" not in request.headers


async def test_age_counts_from_the_snapshot_and_resets_on_each_change():
    gate = asyncio.Event()
    script = good_script(WaitFor(gate), sse(change_record("WeatherData", {"AirTemp": "20"})), WaitFor(asyncio.Event()))
    rig = make_rig(Conn(script=script))
    source = rig.source
    assert source.age_s(NOW0) is None

    async with contextlib.aclosing(source.ticks()) as ticks:
        await _next(ticks)
        assert source.age_s(NOW0 + timedelta(seconds=7)) == 7.0
        rig.now.advance(30)
        gate.set()
        await _next(ticks)
        assert source.age_s(rig.now()) == 0.0
        assert source.age_s(rig.now() + timedelta(seconds=2.5)) == 2.5


async def test_age_grows_with_the_clock_when_no_event_arrives():
    rig = make_rig(Conn(script=good_script(WaitFor(asyncio.Event()))))

    await take(rig.source, 1)

    assert rig.source.age_s(NOW0) == 0.0
    assert rig.source.age_s(NOW0 + timedelta(seconds=5)) == 5.0
    assert rig.source.age_s(NOW0 + timedelta(seconds=125)) == 125.0


async def test_the_default_clock_is_the_utc_wall_clock():
    fake = FakeFeed(Conn(script=good_script(WaitFor(asyncio.Event()))))
    source = FeedSource(FeedOptions(transport=fake.transport(), sleep=ManualSleep(), monotonic=FakeClock()))

    await take(source, 1)

    head = source.data_head
    assert head is not None
    assert head.utcoffset() == timedelta(0)
    assert abs(head - datetime.now(UTC)) < timedelta(minutes=5)


FAR_STAMP_TEXT = "2099-01-01T00:00:00Z"
FAR_STAMP = datetime(2099, 1, 1, tzinfo=UTC).timestamp()


def _stamp_text(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


async def _clock_after_first_change(now: datetime, stamp: str) -> float | None:
    """Return the map clock after a snapshot at the wall clock `now` and one Weather change with the stamp `stamp`."""
    change = sse(change_record("WeatherData", {"AirTemp": "20"}, stamp))
    rig = make_rig(Conn(script=edited_snapshot_script(lambda result: None, change, WaitFor(asyncio.Event()))))
    rig.now.value = now
    await take(rig.source, 2)
    return rig.source._map.clock


async def test_a_snapshot_heartbeat_near_now_seeds_the_map_clock():
    clock = await _clock_after_first_change(HEARTBEAT + timedelta(seconds=7), FAR_STAMP_TEXT)

    assert clock == HEARTBEAT.timestamp() + 150.0


async def test_a_stale_snapshot_heartbeat_does_not_seed_the_map_clock():
    now = HEARTBEAT + timedelta(seconds=6_688)
    true_stamp = now + timedelta(seconds=1)

    follows_the_true_stamp = await _clock_after_first_change(now, _stamp_text(true_stamp))
    holds_a_far_stamp = await _clock_after_first_change(now, FAR_STAMP_TEXT)

    assert follows_the_true_stamp == pytest.approx(true_stamp.timestamp(), abs=0.001)
    # The stated limit of a map with no seed: the first stamp sets the clock with no check.
    assert holds_a_far_stamp == FAR_STAMP


async def test_a_session_switch_seeds_the_map_clock_from_the_state_heartbeat():
    switch = sse(change_record("SessionInfo", {"Key": 99_999}, FAR_STAMP_TEXT))
    near = make_rig(Conn(script=edited_snapshot_script(lambda result: None, switch, WaitFor(asyncio.Event()))))
    near.now.value = HEARTBEAT + timedelta(seconds=7)
    stale = make_rig(Conn(script=edited_snapshot_script(lambda result: None, switch, WaitFor(asyncio.Event()))))
    stale.now.value = HEARTBEAT + timedelta(seconds=6_688)

    for rig in (near, stale):
        await take(rig.source, 2)

    assert near.source.generation == 1
    assert near.source._map.clock == HEARTBEAT.timestamp() + 150.0
    assert stale.source._map.clock == FAR_STAMP
