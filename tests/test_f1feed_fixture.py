"""The committed Practice 2 fixture: its size, its README and the state that a replay gives."""

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import derive_session_switch_literals as derive

from pitwall.f1feed.merge import FeedState, apply_change, start_state
from pitwall.f1feed.stream import iter_records

FOLDER = Path(__file__).parent / "fixtures" / "f1feed"
FIXTURE = FOLDER / "practice-2-trimmed.txt"
MAX_FIXTURE_BYTES = 200_000
RECORD_SEPARATOR = b"\x1e"


def fixture_lines() -> list[str]:
    return FIXTURE.read_text(encoding="utf-8").splitlines()


async def replay() -> FeedState:
    """Replay the fixture as event-stream bytes through the package, and return the last state."""

    async def chunks():
        for line in fixture_lines():
            yield b"data:" + line.encode() + RECORD_SEPARATOR + b"\n"

    state = FeedState({}, frozenset())
    async for record in iter_records(chunks()):
        if record.get("type") == 3:
            state = start_state(record["result"], record["result"])
        elif record.get("type") == 1:
            topic, change, _ = record["arguments"]
            state = apply_change(state, topic, change)
    return state


def test_fixture_is_under_the_size_cap():
    assert FIXTURE.stat().st_size <= MAX_FIXTURE_BYTES


def test_fixture_readme_names_the_source_and_the_trim_rule():
    text = (FOLDER / "README.md").read_text(encoding="utf-8")

    assert "Practice 2" in text
    assert "2026-12-04" in text
    assert "livetiming" in text
    assert "scripts/make_f1feed_fixture.py" in text
    for part in ("handshake", "snapshot", "3 type 6 pings", "TimingData", "first 200"):
        assert part in text


def test_fixture_has_the_shape_of_the_trim_rule():
    records = [json.loads(line) for line in fixture_lines()]

    assert len(records) == 596
    assert records[0] == {}
    assert records[1]["type"] == 3
    assert [record["type"] for record in records[2:]].count(6) == 3
    assert {record["type"] for record in records[2:]} == {1, 6}
    assert all(record["target"] == "feed" for record in records if record.get("type") == 1)
    timing = [record for record in records if record.get("type") == 1 and record["arguments"][0] == "TimingData"]
    assert len(timing) == 200


async def test_fixture_replay_gives_the_pinned_state():
    state = await replay()

    topics = state.topics
    messages = topics["RaceControlMessages"]["Messages"]
    assert len(topics) == 14
    assert len(messages) == 108
    assert messages[77] is None
    assert messages[86] is None
    assert sorted(topics["PitLaneTimeCollection"]["PitTimes"], key=int) == ["1", "6", "23", "27", "43", "81"]
    assert len(topics["TimingData"]["Lines"]) == 22
    assert state.dropped == 0


SWITCH_FIXTURE = FOLDER / "qualifying-switch-trimmed.txt"
ALWAYS_KEY_FRAME = ("Heartbeat", "WeatherData", "TrackStatus", "SessionInfo")


async def replay_switch() -> AsyncIterator[tuple[int, str | None, Any, FeedState]]:
    """Replay the switch fixture through the stream reader. Yield (record number, topic, change, state) after each record."""

    async def chunks():
        for line in SWITCH_FIXTURE.read_text(encoding="utf-8").splitlines():
            yield b"data:" + line.encode() + RECORD_SEPARATOR + b"\n"

    state = FeedState({}, frozenset())
    number = 0
    async for record in iter_records(chunks()):
        number += 1
        topic = change = None
        if record.get("type") == 3:
            state = start_state(record["result"], record["result"])
        elif record.get("type") == 1:
            topic, change, _ = record["arguments"]
            state = apply_change(state, topic, change)
        yield number, topic, change, state


async def test_replay_of_the_switch_leaves_no_field_of_the_old_session():
    states = {number: state async for number, _, _, state in replay_switch()}
    before = states[derive.EXPECTED["switch SessionInfo record"] - 1].topics
    after = states[derive.EXPECTED["TimingData rebuild record"]].topics

    old_cars = before["TimingData"]["Lines"].values()
    assert len(old_cars) == derive.EXPECTED["snapshot cars"]
    assert any("NumberOfLaps" in car and "NumberOfPitStops" in car for car in old_cars)
    assert "Number" in before["SessionInfo"]
    cars = after["TimingData"]["Lines"]
    assert len(cars) == derive.EXPECTED["rebuild cars"]
    for body in cars.values():
        assert "NumberOfLaps" not in body
        assert "NumberOfPitStops" not in body
        assert not body.get("LastLapTime", {}).get("Value")
    assert "Number" not in after["SessionInfo"]
    assert after["SessionInfo"]["Key"] == derive.EXPECTED["switch SessionInfo key"]


async def test_topics_that_always_carry_a_key_frame_equal_their_last_change():
    checked = dict.fromkeys(ALWAYS_KEY_FRAME, 0)

    async for _, topic, change, state in replay_switch():
        if topic in ALWAYS_KEY_FRAME:
            assert state.topics[topic] == change, topic
            checked[str(topic)] += 1

    assert all(count > 0 for count in checked.values()), checked
