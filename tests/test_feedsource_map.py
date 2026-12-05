"""FeedSource holds the map state and gives the estimated markers (SPEC 24, criteria 20 to 24 and 41)."""

import asyncio
import copy
from collections.abc import Callable
from typing import Any

import pytest
from f1feed_fakes import Conn, Drop, WaitFor, change_record, sse
from feed_live_fakes import TickPump, fixture_records, make_rig, take, timing_only_script
from trackmodel_fakes import golden, golden_track

from pitwall.feedsource import notices
from pitwall.feedsource.source import FeedOptions, FeedSource
from pitwall.trackmodel import TrackProblem, load_shipped, point_at

SNAPSHOT_TICKS = 201
HEARTBEAT = {"Utc": "2026-12-04T13:45:38Z"}


def _timing_records() -> list[dict[str, Any]]:
    return [r for r in fixture_records()[2:] if r.get("type") == 1 and r["arguments"][0] == "TimingData"]


def _script(edit: Callable[[dict[str, Any]], None], *tail: Any, gate: asyncio.Event | None = None) -> list[Any]:
    """Return the timing-only script with `edit` applied to the result of the snapshot, then the tail.

    A `gate` holds the stream after the snapshot, so a test can read the map state of the snapshot tick alone.
    """
    records = copy.deepcopy(fixture_records())
    edit(records[1]["result"])
    held = [] if gate is None else [WaitFor(gate)]
    return [*(sse(r) for r in records[:2]), *held, *(sse(r) for r in _timing_records()), *tail]


def _no_edit(_result: dict[str, Any]) -> None:
    """Leave the snapshot as it is."""


def _circuit_key(key: int) -> Callable[[dict[str, Any]], None]:
    def edit(result: dict[str, Any]) -> None:
        result["SessionInfo"]["Meeting"]["Circuit"]["Key"] = key

    return edit


def _short_layout(result: dict[str, Any]) -> None:
    for body in result["TimingData"]["Lines"].values():
        body["Sectors"][2]["Segments"].pop()


def _stamp_after(seconds: int) -> str:
    base = golden()["fixture"]["clock_stamp"]
    total = int(base[11:13]) * 3600 + int(base[14:16]) * 60 + int(base[17:19]) + seconds
    return f"{base[:11]}{total // 3600:02d}:{total % 3600 // 60:02d}:{total % 60:02d}{base[19:]}"


def _expected_points() -> dict[int, tuple[float, float]]:
    track = golden_track()
    found = {}
    for driver, (distance, _mode) in golden()["fixture"]["distances"].items():
        point = point_at(track, distance)
        found[int(driver)] = (point.x, point.y)
    return found


def _as_pairs(markers: dict[int, Any]) -> dict[int, tuple[float, float]]:
    return {driver: (point.x, point.y) for driver, point in markers.items()}


async def test_fixture_replay_gives_the_pinned_markers():
    rig = make_rig(Conn(script=timing_only_script(WaitFor(asyncio.Event()))))

    await take(rig.source, SNAPSHOT_TICKS)

    assert rig.source.map_track == load_shipped(70)
    assert rig.source.map_text is None
    markers = _as_pairs(rig.source.markers())
    expected = _expected_points()
    assert len(markers) == 19
    assert markers.keys() == expected.keys()
    for driver, point in markers.items():
        assert point == pytest.approx(expected[driver], abs=1e-3)


@pytest.mark.parametrize("offset", ["0", "90", "120", "121"])
async def test_the_number_of_markers_follows_the_feed_time(offset):
    heartbeat = sse(change_record("Heartbeat", HEARTBEAT, _stamp_after(int(offset))))
    rig = make_rig(Conn(script=timing_only_script(heartbeat, WaitFor(asyncio.Event()))))

    await take(rig.source, SNAPSHOT_TICKS + 1)

    assert len(rig.source.markers()) == golden()["fixture"]["counts_at"][offset]


async def test_markers_ignore_the_local_clock():
    plain = make_rig(Conn(script=timing_only_script(WaitFor(asyncio.Event()))))
    jumping = make_rig(Conn(script=timing_only_script(WaitFor(asyncio.Event()))))
    jumping.now.advance(2 * 86400)
    pump = TickPump(jumping.source)

    await take(plain.source, SNAPSHOT_TICKS)
    for count in range(SNAPSHOT_TICKS):
        await pump.next()
        if count == 100:
            jumping.now.advance(5 * 86400)

    assert _as_pairs(jumping.source.markers()) == _as_pairs(plain.source.markers())
    assert len(jumping.source.markers()) == 19
    await pump.stop()


async def test_a_client_reconnect_clears_the_crossings():
    first = Conn(script=timing_only_script(Drop()))
    gate = asyncio.Event()
    second = Conn(conn_id="id-2", script=_script(_no_edit, WaitFor(asyncio.Event()), gate=gate))
    rig = make_rig(first, second)
    pump = TickPump(rig.source)
    for _ in range(SNAPSHOT_TICKS):
        await pump.next()
    assert len(rig.source.markers()) == 19

    (await rig.sleep.arrived(2.0)).release()
    await pump.next()

    assert rig.source.generation == 1
    assert rig.source.markers() == {}
    assert rig.source.map_text is None
    gate.set()
    for _ in range(200):
        await pump.next()
    assert len(rig.source.markers()) == 19
    await pump.stop()


async def test_a_restart_clears_the_crossings():
    bad_stamp = sse(change_record("WeatherData", {"AirTemp": "20"}, "9999-12-31T23:59:59-05:00"))
    first = Conn(script=timing_only_script(bad_stamp))
    second = Conn(conn_id="id-2", script=_script(_no_edit, WaitFor(asyncio.Event()), gate=asyncio.Event()))
    rig = make_rig(first, second)
    pump = TickPump(rig.source)
    for _ in range(SNAPSHOT_TICKS):
        await pump.next()
    assert len(rig.source.markers()) == 19

    (await rig.sleep.arrived(2.0)).release()
    await pump.next()

    assert rig.source.restarts == 1
    assert rig.source.markers() == {}
    await pump.stop()


async def test_a_new_snapshot_reads_the_layout_again():
    first = Conn(script=timing_only_script(Drop()))
    second = Conn(conn_id="id-2", script=_script(_short_layout, WaitFor(asyncio.Event()), gate=asyncio.Event()))
    rig = make_rig(first, second)
    pump = TickPump(rig.source)
    for _ in range(SNAPSHOT_TICKS):
        await pump.next()
    assert rig.source.map_text is None

    (await rig.sleep.arrived(2.0)).release()
    await pump.next()

    assert rig.source.map_text == notices.MAP_LAYOUT
    assert rig.source.markers() == {}
    await pump.stop()


async def _tower_events(rig, count):
    return [tick.events for tick in await take(rig.source, count)]


async def test_unknown_circuit_leaves_the_tick_stream_unchanged():
    shipped = make_rig(Conn(script=timing_only_script(WaitFor(asyncio.Event()))))
    unknown = make_rig(Conn(script=_script(_circuit_key(71), WaitFor(asyncio.Event()))))

    base = await _tower_events(shipped, SNAPSHOT_TICKS)
    other = await _tower_events(unknown, SNAPSHOT_TICKS)

    assert other == base
    assert unknown.source.map_track is None
    assert unknown.source.map_text == notices.MAP_NO_CIRCUIT
    assert unknown.source.markers() == {}


async def test_bad_data_file_leaves_the_tick_stream_unchanged():
    shipped = make_rig(Conn(script=timing_only_script(WaitFor(asyncio.Event()))))
    broken = make_rig(
        Conn(script=timing_only_script(WaitFor(asyncio.Event()))), tracks=lambda _key: TrackProblem("bad_file")
    )

    base = await _tower_events(shipped, SNAPSHOT_TICKS)
    other = await _tower_events(broken, SNAPSHOT_TICKS)

    assert other == base
    assert broken.source.map_track is None
    assert broken.source.map_text == notices.MAP_BAD_DATA
    assert broken.source.markers() == {}


def test_options_reject_a_tracks_loader_that_is_not_callable():
    with pytest.raises(ValueError, match="tracks"):
        FeedOptions(tracks="yas-marina")  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type] - the test passes a bad value on purpose


def test_the_default_loader_is_load_shipped():
    assert FeedOptions().tracks is load_shipped


def test_a_new_source_has_no_track_no_text_and_no_marker():
    source = FeedSource()

    assert (source.map_track, source.map_text, source.markers()) == (None, None, {})


async def test_a_circuit_switch_inside_one_connection_clears_the_map():
    changes = _timing_records()
    switch = change_record("SessionInfo", {"Meeting": {"Circuit": {"Key": 71}}}, changes[99]["arguments"][2])
    records = fixture_records()
    items = [sse(r) for r in [*records[:2], *changes[:100], switch, *changes[100:]]]
    rig = make_rig(Conn(script=[*items, WaitFor(asyncio.Event())]))

    ticks = await take(rig.source, 1 + 100 + 1 + 100)

    assert len(ticks) == 202
    assert rig.source.map_track is None
    assert rig.source.map_text == notices.MAP_NO_CIRCUIT
    assert rig.source.markers() == {}
