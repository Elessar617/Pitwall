"""The tracked Qualifying switch fixture: its size, its README and the records that it holds (SPEC 25, criteria 4, 5)."""

import json
from pathlib import Path

import derive_session_switch_literals as derive

FOLDER = Path(__file__).parent / "fixtures" / "f1feed"
FIXTURE = FOLDER / "qualifying-switch-trimmed.txt"
README = FOLDER / "README.md"
MAX_FIXTURE_BYTES = 150_000


def fixture_lines() -> list[str]:
    return FIXTURE.read_text(encoding="utf-8").splitlines()


def test_fixture_is_inside_the_size_budget():
    data = FIXTURE.read_bytes()

    assert len(data) <= MAX_FIXTURE_BYTES
    assert data.endswith(b"\n")
    assert not data.endswith(b"\n\n")
    assert all(isinstance(json.loads(line), dict) for line in fixture_lines())


def test_readme_states_the_trim_rule_and_the_size():
    text = README.read_text(encoding="utf-8")
    data = FIXTURE.read_bytes()

    assert "qualifying-switch-trimmed.txt" in text
    assert "scripts/make_session_switch_fixture.py" in text
    assert f"{len(fixture_lines())} lines and {len(data)} bytes" in text
    for part in ("2026-12-05T14:18:27.373Z", "2026-12-05T13:55:00Z", "NumberOfPitStops", "SessionInfo", "handshake"):
        assert part in text
    assert "data/" not in text


def test_fixture_holds_the_pinned_switch_records():
    records = [json.loads(line) for line in fixture_lines()]
    snapshot = records[1]["result"]
    changes = [(number, r["arguments"]) for number, r in enumerate(records, start=1) if r.get("type") == 1]
    switch = next(n for n, (topic, ch, _) in changes if topic == "SessionInfo" and ch.get("Key") == 11432)
    timing_kf = next(n for n, (topic, ch, _) in changes if topic == "TimingData" and ch.get("_kf") is True)
    rebuild = next(n for n, (topic, ch, _) in changes if topic == "TimingData" and n > timing_kf and ch["Lines"])
    messages_kf = next(n for n, (topic, ch, _) in changes if topic == "RaceControlMessages" and ch.get("_kf") is True)
    first_pit: dict[str, int] = {}
    for number, (topic, change, _) in changes:
        for car, body in (change.get("Lines") or {}).items() if topic == "TimingData" and number > switch else ():
            if "NumberOfPitStops" in body:
                first_pit.setdefault(car, number)
    expected = derive.EXPECTED

    assert snapshot["SessionInfo"]["Key"] == expected["snapshot SessionInfo key"]
    assert len(snapshot["TimingData"]["Lines"]) == expected["snapshot cars"]
    assert switch == expected["switch SessionInfo record"]
    assert timing_kf == expected["TimingData key frame record"]
    assert rebuild == expected["TimingData rebuild record"]
    assert len(records[rebuild - 1]["arguments"][1]["Lines"]) == expected["rebuild cars"]
    assert messages_kf == expected["RaceControlMessages key frame record"]
    assert len(first_pit) == expected["cars with a pit count after the switch"]
    assert records[messages_kf - 1]["arguments"][1]["Messages"][0]["Message"] == expected["key frame message"]
