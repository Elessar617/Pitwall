"""The committed Practice 2 fixture: its size, its README and the state that a replay gives."""

import json
from pathlib import Path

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
