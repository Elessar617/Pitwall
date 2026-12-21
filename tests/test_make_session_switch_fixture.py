"""Tests for scripts/make_session_switch_fixture.py on small made-up recordings (SPEC 25, criteria 1 to 3)."""

import json
from pathlib import Path

import make_session_switch_fixture as mod
import pytest
from deep_json import OPEN_LIST

HANDSHAKE = "{}"
SNAPSHOT = json.dumps({"type": 3, "invocationId": "0", "result": {"Heartbeat": {}}})
HEADER = [HANDSHAKE, SNAPSHOT]
DAY = "2026-12-05T"


def feed(topic, change, stamp):
    return json.dumps({"type": 1, "target": "feed", "arguments": [topic, change, stamp]}, separators=(",", ":"))


def pit_change():
    return {"Lines": {"12": {"NumberOfPitStops": 1}}}


def plain_timing():
    return {"Lines": {"12": {"Position": "3"}}}


# Each case is (id, line, kept). The stamps sit at the two limits of the rule, one step before and one step after.
CASES = [
    ("a record at LAST_STAMP", feed("SessionInfo", {"Key": 1}, DAY + "14:18:27.373Z"), True),
    ("a record 1 ms after LAST_STAMP", feed("SessionInfo", {"Key": 1}, DAY + "14:18:27.374Z"), False),
    ("a 2-digit fraction before LAST_STAMP", feed("TrackStatus", {"Status": "1"}, DAY + "14:18:27.37Z"), True),
    ("a 2-digit fraction after LAST_STAMP", feed("TrackStatus", {"Status": "1"}, DAY + "14:18:27.38Z"), False),
    ("a 3-digit fraction after a 2-digit one", feed("TrackStatus", {"Status": "1"}, DAY + "14:18:27.379Z"), False),
    ("no fraction before LAST_STAMP", feed("SessionInfo", {"Key": 1}, DAY + "14:18:27Z"), True),
    ("no fraction after LAST_STAMP", feed("SessionInfo", {"Key": 1}, DAY + "14:18:28Z"), False),
    ("7 digits before LAST_STAMP", feed("SessionInfo", {"Key": 1}, DAY + "14:18:27.3729999Z"), True),
    ("7 digits after LAST_STAMP", feed("SessionInfo", {"Key": 1}, DAY + "14:18:27.3740000Z"), False),
    ("a record at BURST_END", feed("Heartbeat", {"Utc": "x"}, DAY + "13:55:00Z"), True),
    ("a record 1 ms after BURST_END", feed("Heartbeat", {"Utc": "x"}, DAY + "13:55:00.001Z"), False),
    ("a 2-digit fraction before BURST_END", feed("Heartbeat", {"Utc": "x"}, DAY + "13:54:59.99Z"), True),
    ("a burst record of a topic that the rule does not name", feed("TeamRadio", {"n": 1}, DAY + "13:50:00Z"), True),
    ("a TimingData record with a pit count", feed("TimingData", pit_change(), DAY + "14:00:00.5Z"), True),
    ("a TimingData record with no pit count", feed("TimingData", plain_timing(), DAY + "14:00:00.5Z"), False),
    ("a TimingData record with a pit count after LAST_STAMP", feed("TimingData", pit_change(), DAY + "14:19Z"), False),
    ("a TimingData record whose Lines is no dict", feed("TimingData", {"Lines": [1]}, DAY + "14:00:00Z"), False),
    ("a TimingData burst record with no pit count", feed("TimingData", plain_timing(), DAY + "13:50:00Z"), True),
    ("a RaceControlMessages record", feed("RaceControlMessages", {"Messages": {}}, DAY + "14:10:00Z"), True),
    ("a Heartbeat record after BURST_END", feed("Heartbeat", {"Utc": "x"}, DAY + "14:00:00Z"), False),
    ("a ping after BURST_END", '{"type":6}', False),
    ("a ping before BURST_END", '{"type":6}', False),
    ("a blank line", "", False),
]


@pytest.mark.parametrize(("line", "kept"), [(line, kept) for _, line, kept in CASES], ids=[c[0] for c in CASES])
def test_trim_rule_keeps_and_drops_each_case(line, kept):
    trimmed = mod.trim([*HEADER, line])

    assert trimmed == [*HEADER, line] if kept else trimmed == HEADER


def test_trim_keeps_the_original_order_of_the_kept_lines():
    first = feed("Heartbeat", {"n": 1}, DAY + "13:50:00Z")
    dropped = feed("Heartbeat", {"n": 2}, DAY + "14:00:00Z")
    second = feed("SessionInfo", {"n": 3}, DAY + "14:00:00Z")
    third = feed("TimingData", pit_change(), DAY + "14:10:00Z")

    assert mod.trim([*HEADER, first, dropped, second, '{"type":6}', third]) == [*HEADER, first, second, third]


def write_raw(path, lines):
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")


def sample_lines():
    return [
        *HEADER,
        '{"type":6}',
        *(line for _, line, _ in CASES if line),
        feed("TimingData", pit_change(), DAY + "14:18:27.373Z"),
    ]


def test_output_does_not_change_when_records_are_appended(tmp_path):
    raw, grown = tmp_path / "raw.txt", tmp_path / "grown.txt"
    lines = sample_lines()
    write_raw(raw, lines)
    late = [
        feed("TimingData", pit_change(), DAY + "14:18:27.374Z"),
        feed("SessionInfo", {"Key": 2}, DAY + "14:30:00Z"),
        feed("RaceControlMessages", {"Messages": {}}, DAY + "15:00:00.1234567Z"),
        '{"type":6}',
    ]
    write_raw(grown, [*lines, *late])
    first, second, third = tmp_path / "a.txt", tmp_path / "b.txt", tmp_path / "c.txt"

    assert mod.main([str(raw), "--out", str(first)]) == mod.EXIT_OK
    assert mod.main([str(grown), "--out", str(second)]) == mod.EXIT_OK
    assert mod.main([str(grown), "--out", str(third)]) == mod.EXIT_OK

    assert first.read_bytes() == second.read_bytes() == third.read_bytes()
    assert first.read_bytes().endswith(b"\n")
    assert first.read_text(encoding="utf-8").splitlines() == mod.trim(lines)


def test_main_prints_one_summary_line_on_success(tmp_path, capsys):
    raw, out = tmp_path / "raw.txt", tmp_path / "o.txt"
    write_raw(raw, sample_lines())

    assert mod.main([str(raw), "--out", str(out)]) == mod.EXIT_OK

    shown = capsys.readouterr()
    assert shown.err == ""
    assert shown.out == f"lines={len(out.read_text(encoding='utf-8').splitlines())} bytes={out.stat().st_size}\n"


BAD_LINES = {
    "a line that is not JSON": "not json",
    "a line nested past the recursion limit": OPEN_LIST,
    "a feed record with no arguments": '{"type":1,"target":"feed"}',
    "a feed record with empty arguments": '{"type":1,"target":"feed","arguments":[]}',
    "a feed record whose topic is no text": feed(["Heartbeat"], {}, DAY + "13:50:00Z"),
    "a feed record with no stamp": '{"type":1,"target":"feed","arguments":["Heartbeat",{}]}',
    "a feed record with a stamp that is no text": '{"type":1,"target":"feed","arguments":["Heartbeat",{},5]}',
    "a feed record with a stamp that is no time": feed("Heartbeat", {}, "yesterday"),
    "a feed record with a stamp that has no zone": feed("Heartbeat", {}, "2026-12-05T13:50:00"),
}


def refusal_cases(tmp_path):
    """Return (id, argv, expected exit code, the path that must not exist or must keep its bytes)."""
    good = tmp_path / "good.txt"
    write_raw(good, sample_lines())
    cases = {}
    cases["a missing input"] = ([str(tmp_path / "none.txt"), "--out", str(tmp_path / "o.txt")], mod.EXIT_SOURCE)
    for name, bad in BAD_LINES.items():
        raw = tmp_path / f"bad-{len(cases)}.txt"
        write_raw(raw, [*HEADER, bad])
        cases[name] = ([str(raw), "--out", str(tmp_path / "o.txt")], mod.EXIT_SOURCE)
    for name, first_two in {
        "a first line that is no handshake": ["SECRET=1", SNAPSHOT],
        "a second line that is no snapshot": [HANDSHAKE, feed("Heartbeat", {}, DAY + "13:50:00Z")],
        "a snapshot with no dict result": [HANDSHAKE, '{"type":3,"result":[1]}'],
    }.items():
        raw = tmp_path / f"head-{len(cases)}.txt"
        write_raw(raw, first_two)
        cases[name] = ([str(raw), "--out", str(tmp_path / "o.txt")], mod.EXIT_SOURCE)
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me\n", encoding="utf-8")
    link, dangling, hard = tmp_path / "link.txt", tmp_path / "dangling.txt", tmp_path / "hard.txt"
    link.symlink_to(victim)
    dangling.symlink_to(tmp_path / "missing.txt")
    hard.hardlink_to(good)
    cases["an out that is a symlink"] = ([str(good), "--out", str(link)], mod.EXIT_USAGE)
    cases["an out that is a dangling symlink"] = ([str(good), "--out", str(dangling)], mod.EXIT_USAGE)
    cases["an out that is the input"] = ([str(good), "--out", str(good)], mod.EXIT_USAGE)
    cases["an out that is a hard link of the input"] = ([str(good), "--out", str(hard)], mod.EXIT_USAGE)
    return cases


NAMES = [
    "a missing input",
    *BAD_LINES,
    "a first line that is no handshake",
    "a second line that is no snapshot",
    "a snapshot with no dict result",
    "an out that is a symlink",
    "an out that is a dangling symlink",
    "an out that is the input",
    "an out that is a hard link of the input",
]


@pytest.mark.parametrize("name", NAMES)
def test_script_exit_codes_and_no_output_file_on_refusal(tmp_path, capsys, name):
    argv, code = refusal_cases(tmp_path)[name]
    guarded = {p: p.read_bytes() for p in (tmp_path / "good.txt", tmp_path / "victim.txt") if p.exists()}
    before = sorted(tmp_path.rglob("*"))

    assert mod.main(argv) == code

    shown = capsys.readouterr()
    assert shown.out == ""
    assert shown.err.startswith("make_session_switch_fixture: ")
    assert len(shown.err.splitlines()) == 1
    assert not (tmp_path / "o.txt").exists()
    assert not (tmp_path / "missing.txt").exists()
    assert {p: p.read_bytes() for p in guarded} == guarded
    assert sorted(tmp_path.rglob("*")) == before  # so no scratch file stays, whatever its name is


def test_main_runs_as_a_script(tmp_path):
    import runpy
    import sys

    raw, out = tmp_path / "raw.txt", tmp_path / "o.txt"
    write_raw(raw, sample_lines())
    saved = sys.argv
    sys.argv = ["make_session_switch_fixture.py", str(raw), "--out", str(out)]
    try:
        with pytest.raises(SystemExit) as caught:
            runpy.run_path(str(Path(mod.__file__)), run_name="__main__")
    finally:
        sys.argv = saved

    assert caught.value.code == 0
    assert out.exists()


def test_a_record_with_unicode_line_breaks_stays_one_record(tmp_path):
    breaks = chr(0x85) + chr(0x2028) + chr(0x2029)
    odd = json.dumps(
        {"type": 1, "target": "feed", "arguments": ["TeamRadio", {"n": f"a{breaks}b"}, DAY + "13:50:00Z"]},
        separators=(",", ":"),
        ensure_ascii=False,
    )
    raw, out = tmp_path / "raw.txt", tmp_path / "o.txt"
    raw.write_bytes(("\n".join([*HEADER, odd]) + "\n").encode("utf-8"))

    assert mod.main([str(raw), "--out", str(out)]) == 0

    assert out.read_bytes().decode("utf-8").split("\n") == [*HEADER, odd, ""]


def test_a_record_with_a_carriage_return_stays_one_record(tmp_path):
    odd = feed("TeamRadio", {"n": 1}, DAY + "13:50:00Z").replace('"type":1,', '"type":1,\r', 1)
    raw, out = tmp_path / "raw.txt", tmp_path / "o.txt"
    raw.write_bytes(("\n".join([*HEADER, odd]) + "\n").encode("utf-8"))

    assert mod.main([str(raw), "--out", str(out)]) == 0

    assert "\r" in odd
    assert out.read_bytes().decode("utf-8").split("\n") == [*HEADER, odd, ""]
