"""Tests for scripts/make_f1feed_fixture.py on small made-up recordings."""

import json
from pathlib import Path

import make_f1feed_fixture as mod
import pytest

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


def test_the_main_entry_runs_as_a_script(tmp_path):
    import runpy
    import sys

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
