"""Tests for scripts/make_f1feed_fixture.py on small made-up recordings."""

import json
import sys
from pathlib import Path

import make_f1feed_fixture as mod
import pytest
from deep_json import OPEN_LIST

FIXTURE = Path(__file__).parent / "fixtures" / "f1feed" / "practice-2-trimmed.txt"


def feed(topic, change, stamp="2026-12-04T13:45:05.11Z"):
    return json.dumps({"type": 1, "target": "feed", "arguments": [topic, change, stamp]}, separators=(",", ":"))


def raw_lines(timing=300):
    lines = ["{}", json.dumps({"type": 3, "invocationId": "0", "result": {"Heartbeat": {}}})]
    for number in range(6):
        lines.append('{"type":6}')
        lines.append(feed("Heartbeat", {"n": number}))
        lines.extend(feed("TimingData", {"n": number * 1000 + step}) for step in range(timing // 6))
        lines.append(feed("TeamRadio", {"n": number}))
    return lines


def test_trim_keeps_the_rule_records_and_drops_the_rest():
    lines = raw_lines()

    trimmed = mod.trim(lines)

    kinds = [mod.classify(line) for line in trimmed]
    assert trimmed[:2] == lines[:2]
    assert kinds.count((6, None)) == 3
    assert kinds.count((1, "TimingData")) == 200
    assert kinds.count((1, "Heartbeat")) == 6
    assert kinds.count((1, "TeamRadio")) == 6
    assert len(trimmed) == 2 + 3 + 200 + 12
    remaining = iter(lines)
    assert all(line in remaining for line in trimmed)


def test_trim_keeps_the_first_three_pings_and_the_first_200_timing_records():
    lines = raw_lines()

    trimmed = mod.trim(lines)

    timing = [line for line in lines if mod.classify(line) == (1, "TimingData")]
    assert [line for line in trimmed if mod.classify(line) == (1, "TimingData")] == timing[:200]
    assert len([line for line in lines if mod.classify(line) == (6, None)]) == 6
    assert len([line for line in trimmed if mod.classify(line) == (6, None)]) == 3


def test_trim_drops_records_of_an_unknown_type_and_a_blank_line():
    lines = ["{}", '{"type":3,"result":{}}', "", '{"type":7}', '{"type":2}', feed("Heartbeat", {})]

    assert mod.trim(lines) == [lines[0], lines[1], lines[5]]


HANDSHAKE = "{}"
SNAPSHOT = json.dumps({"type": 3, "invocationId": "0", "result": {"Heartbeat": {}}})


@pytest.mark.parametrize(
    "first_two",
    [
        ["SECRET_KEY=abc123", "OTHER=zzz"],
        ["[]", SNAPSHOT],
        ["5", SNAPSHOT],
        [HANDSHAKE, "{}"],
        [HANDSHAKE, "[]"],
        [HANDSHAKE, '{"type":3,"result":[1]}'],
        [HANDSHAKE, '{"type":3}'],
        [HANDSHAKE, feed("Heartbeat", {})],
        ['{"type":6}', SNAPSHOT],
        ['{"error":"x"}', SNAPSHOT],
        [SNAPSHOT, HANDSHAKE],
        [HANDSHAKE],
        [],
    ],
    ids=lambda lines: repr(lines)[:40],
)
def test_trim_rejects_first_lines_that_are_not_a_handshake_and_snapshot(tmp_path, capsys, first_two):
    lines = [*first_two, feed("Heartbeat", {"n": 1}), '{"type":6}']
    raw = tmp_path / "raw.txt"
    raw.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = tmp_path / "o.txt"

    with pytest.raises(mod.SourceError):
        mod.trim(lines)
    assert mod.main([str(raw), "--out", str(out)]) == mod.EXIT_SOURCE

    assert "first two lines" in capsys.readouterr().err
    assert not out.exists()


@pytest.mark.parametrize("lines", [[], [HANDSHAKE]])
def test_trim_rejects_an_input_with_fewer_than_two_lines(lines):
    with pytest.raises(mod.SourceError):
        mod.trim(lines)


def test_trim_accepts_a_handshake_answer_and_a_snapshot_as_the_first_two_lines():
    lines = [HANDSHAKE, SNAPSHOT, feed("Heartbeat", {})]

    assert mod.trim(lines) == lines


def test_trim_refuses_a_symlink_or_the_input_as_out(tmp_path, capsys):
    raw = tmp_path / "raw.txt"
    raw.write_text("\n".join(raw_lines()) + "\n", encoding="utf-8")
    original = raw.read_bytes()
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me\n", encoding="utf-8")
    link = tmp_path / "link.txt"
    link.symlink_to(victim)
    dangling = tmp_path / "dangling.txt"
    dangling.symlink_to(tmp_path / "missing.txt")
    alias = tmp_path / "." / "raw.txt"
    hard = tmp_path / "hard.txt"
    hard.hardlink_to(raw)

    for out in (link, dangling, raw, alias, hard):
        assert mod.main([str(raw), "--out", str(out)]) == mod.EXIT_USAGE, out
        assert "--out" in capsys.readouterr().err

    assert victim.read_text(encoding="utf-8") == "keep me\n"
    assert not (tmp_path / "missing.txt").exists()
    assert raw.read_bytes() == original


def test_the_verdict_mode_ignores_the_out_path_checks(tmp_path):
    raw = tmp_path / "raw.txt"
    raw.write_text("\n".join(raw_lines()) + "\n", encoding="utf-8")

    assert mod.main([str(raw), "--out", str(raw), "--verdict"]) == mod.EXIT_MISMATCH


MALFORMED_LINES = {
    "a line nested past the recursion limit": OPEN_LIST,
    "a feed record with no arguments": '{"type":1,"target":"feed"}',
    "a feed record with empty arguments": '{"type":1,"target":"feed","arguments":[]}',
    "a feed record whose arguments are no list": '{"type":1,"target":"feed","arguments":5}',
    "a feed record whose arguments are null": '{"type":1,"target":"feed","arguments":null}',
    "a feed record whose topic is no text": '{"type":1,"target":"feed","arguments":[["Heartbeat"],{}]}',
    "a line that is not JSON": "not json",
}


@pytest.mark.parametrize("name", list(MALFORMED_LINES))
def test_trim_maps_a_malformed_line_to_exit_3(tmp_path, capsys, name):
    lines = [HANDSHAKE, SNAPSHOT, feed("Heartbeat", {}), MALFORMED_LINES[name], feed("Heartbeat", {})]
    raw = tmp_path / "raw.txt"
    raw.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = tmp_path / "o.txt"

    assert mod.main([str(raw), "--out", str(out)]) == mod.EXIT_SOURCE
    assert mod.main([str(raw), "--verdict"]) == mod.EXIT_SOURCE

    assert "make_f1feed_fixture:" in capsys.readouterr().err
    assert not out.exists()


def test_trim_output_is_the_same_on_each_run(tmp_path):
    raw = tmp_path / "raw.txt"
    raw.write_text("\n".join(raw_lines()) + "\n", encoding="utf-8")
    first, second = tmp_path / "a.txt", tmp_path / "b.txt"

    assert mod.main([str(raw), "--out", str(first)]) == 0
    assert mod.main([str(raw), "--out", str(second)]) == 0

    assert first.read_bytes() == second.read_bytes()
    assert first.read_bytes().endswith(b"\n")
    assert first.read_text(encoding="utf-8").splitlines() == mod.trim(raw_lines())


def test_a_missing_input_file_exits_with_the_source_code(tmp_path, capsys):
    assert mod.main([str(tmp_path / "none.txt"), "--out", str(tmp_path / "o.txt")]) == mod.EXIT_SOURCE
    assert "make_f1feed_fixture:" in capsys.readouterr().err


def test_a_line_that_is_not_json_exits_with_the_source_code(tmp_path, capsys):
    raw = tmp_path / "raw.txt"
    raw.write_text("{}\n{}\nnot json\n", encoding="utf-8")

    assert mod.main([str(raw), "--out", str(tmp_path / "o.txt")]) == mod.EXIT_SOURCE
    assert "not JSON" in capsys.readouterr().err


def test_verdict_on_the_committed_fixture_prints_expected_and_derived_and_succeeds(capsys):
    assert mod.main([str(FIXTURE), "--verdict"]) == 0

    out = capsys.readouterr().out
    assert out.rstrip().endswith("MATCH VERDICT: SUCCESS")
    assert "RaceControlMessages.Messages items: expected=108 derived=108" in out
    assert "TimingData.Lines keys: expected=22 derived=22" in out


def test_verdict_on_a_small_recording_reports_failure(tmp_path, capsys):
    raw = tmp_path / "raw.txt"
    raw.write_text("\n".join(raw_lines()) + "\n", encoding="utf-8")

    assert mod.main([str(raw), "--verdict"]) == 1

    assert capsys.readouterr().out.rstrip().endswith("MATCH VERDICT: FAILURE")


# The merge makes one call for each level, so a change with this many levels is past the recursion limit. json.loads
# reads the text on each Python version: the lowest limit of json.loads is about 10,000 levels, in Python 3.13.
TOO_MANY_LEVELS = sys.getrecursionlimit()
# A topic and a change for each error that a readable record can raise in the merge or in the count of the pinned values.
UNUSABLE_CHANGES = {
    "too-deep": ("Deep", '{"a":' * TOO_MANY_LEVELS + "1" + "}" * TOO_MANY_LEVELS),
    "topic-is-a-text": ("RaceControlMessages", '"text"'),
    "index-below-zero": ("RaceControlMessages", '{"Messages":{"-1":{}}}'),
    "index-above-the-limit": ("RaceControlMessages", '{"Messages":{"2000":{}}}'),
    "index-of-20-digits": ("RaceControlMessages", '{"Messages":{"99999999999999999999":{}}}'),
}


@pytest.mark.parametrize(("topic", "change"), UNUSABLE_CHANGES.values(), ids=UNUSABLE_CHANGES)
def test_verdict_reports_failure_for_a_change_that_it_cannot_merge(tmp_path, capsys, topic, change):
    raw = tmp_path / "raw.txt"
    line = feed(topic, "CHANGE").replace('"CHANGE"', change)
    # The committed recording alone gives SUCCESS, so this one line is the only cause of the failure.
    raw.write_bytes(FIXTURE.read_bytes() + f"{line}\n".encode())

    code = mod.main([str(raw), "--verdict"])

    shown = capsys.readouterr()
    *pinned, last = shown.out.splitlines()
    assert code == 1
    assert shown.err == ""
    assert [value.rsplit("=", 1)[1] for value in pinned] == ["missing"] * 6
    assert last == "MATCH VERDICT: FAILURE"


def test_verdict_does_not_write_the_output_file(tmp_path):
    raw = tmp_path / "raw.txt"
    raw.write_text("\n".join(raw_lines()) + "\n", encoding="utf-8")
    out = tmp_path / "o.txt"

    mod.main([str(raw), "--out", str(out), "--verdict"])

    assert not out.exists()


def test_derive_merges_lists_with_gaps_and_deleted_keys():
    lines = [
        "{}",
        json.dumps(
            {"type": 3, "result": {"RaceControlMessages": {"Messages": [{"m": 0}] * 77}, "P": {"T": {"1": 1, "2": 2}}}}
        ),
        feed("RaceControlMessages", {"Messages": {"78": {"m": 78}}}),
        feed("P", {"T": {"_deleted": ["1"]}}),
    ]

    derived = mod.derive(lines)

    assert derived["RaceControlMessages.Messages items"] == 79
    assert derived["RaceControlMessages.Messages[77] is None"] is True
    assert derived["RaceControlMessages.Messages[86] is None"] is False
    assert derived["PitLaneTimeCollection.PitTimes keys"] == []
    assert derived["topics"] == 2


def test_derive_merges_the_last_index_below_the_limit():
    lines = [
        "{}",
        json.dumps({"type": 3, "result": {"RaceControlMessages": {"Messages": []}}}),
        feed("RaceControlMessages", {"Messages": {"1999": {"m": 1999}}}),
    ]

    assert mod.derive(lines)["RaceControlMessages.Messages items"] == 2000


def test_the_main_entry_runs_as_a_script(tmp_path):
    import runpy

    raw = tmp_path / "raw.txt"
    raw.write_text("\n".join(raw_lines()) + "\n", encoding="utf-8")
    out = tmp_path / "o.txt"
    argv = ["make_f1feed_fixture.py", str(raw), "--out", str(out)]
    saved = sys.argv
    sys.argv = argv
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
        {"type": 1, "target": "feed", "arguments": ["Heartbeat", {"n": f"a{breaks}b"}, "2026-12-04T13:45:05.11Z"]},
        separators=(",", ":"),
        ensure_ascii=False,
    )
    raw, out = tmp_path / "raw.txt", tmp_path / "o.txt"
    raw.write_bytes(("\n".join([*raw_lines()[:2], odd]) + "\n").encode("utf-8"))

    assert mod.main([str(raw), "--out", str(out)]) == 0

    assert out.read_bytes().decode("utf-8").split("\n") == [*raw_lines()[:2], odd, ""]


def test_a_record_with_a_carriage_return_stays_one_record(tmp_path):
    record = {"type": 1, "target": "feed", "arguments": ["Heartbeat", {"n": 1}, "2026-12-04T13:45:05.11Z"]}
    odd = json.dumps(record, separators=(",", ":")).replace('"type":1,', '"type":1,\r', 1)
    raw, out = tmp_path / "raw.txt", tmp_path / "o.txt"
    raw.write_bytes(("\n".join([*raw_lines()[:2], odd]) + "\n").encode("utf-8"))

    assert mod.main([str(raw), "--out", str(out)]) == 0

    assert "\r" in odd
    assert out.read_bytes().decode("utf-8").split("\n") == [*raw_lines()[:2], odd, ""]
