"""Tests for scripts/make_openf1_excerpt.py on a small made-up capture."""

import json
import os
import re
import runpy
import sys
import tempfile
from pathlib import Path
from typing import Any

import make_openf1_excerpt as mod
import pytest
from deep_json import OPEN_LIST, too_deep_list
from excerpt_fakes import capture, fail_line, run, snapshot, tags

SCRIPT = Path(mod.__file__)


@pytest.fixture
def excerpt(tmp_path: Path) -> tuple[Path, dict[str, int]]:
    dest = tmp_path / "out"
    counts = mod.process_excerpt(capture(tmp_path), dest)
    return dest, counts


def test_laps_keep_latest_seed_per_driver_and_window_records_in_source_order(excerpt):
    dest, _ = excerpt
    assert tags(dest / "laps.json") == ["seed2", "seed1", "inside", "tie-b", "at-start", "newer"]


def test_position_keeps_the_seed_and_the_window_record(excerpt):
    dest, _ = excerpt
    assert tags(dest / "position.json") == ["seed", "in"]


def test_unseeded_streams_keep_only_records_inside_the_half_open_window(excerpt):
    dest, _ = excerpt
    assert tags(dest / "intervals.json") == ["at-start"]
    assert tags(dest / "pit.json") == ["in"]
    assert tags(dest / "race_control.json") == ["in"]


def test_location_uses_the_longer_window_and_a_seed(excerpt):
    dest, _ = excerpt
    assert tags(dest / "location.json") == ["seed", "late-in"]


def test_location_all_downsamples_to_one_hz_and_sorts_by_date_then_driver(excerpt):
    dest, _ = excerpt
    assert tags(dest / "location_all.json") == [
        "d3-seed",
        "d1-seed-late",
        "d3-at-start",
        "d1-first",
        "d2-first",
        "d1-second-1",
        "d1-tie",
        "d2-tie",
    ]


def test_drivers_and_stints_are_copied_whole(excerpt):
    dest, _ = excerpt
    assert json.loads((dest / "drivers.json").read_text(encoding="utf-8")) == [
        {"driver_number": 1},
        {"driver_number": 2},
    ]
    assert json.loads((dest / "stints.json").read_text(encoding="utf-8")) == [{"stint": 1}]


def test_counts_match_the_written_files(excerpt):
    _, counts = excerpt
    assert counts == {
        "drivers.json": 2,
        "stints.json": 1,
        "laps.json": 6,
        "position.json": 2,
        "intervals.json": 1,
        "pit.json": 1,
        "race_control.json": 1,
        "location.json": 2,
        "location_all.json": 8,
    }


def test_manifest_records_counts_and_windows(excerpt):
    dest, counts = excerpt
    manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["generated_by"] == "scripts/make_openf1_excerpt.py"
    assert manifest["meeting_key"] == 1285
    assert manifest["session_key"] == 11291
    assert manifest["circuit_short_name"] == "Montreal"
    assert manifest["seeded_streams"] == ["laps", "location", "position"]
    assert manifest["replay_window"] == {"start": mod.W0_STR, "end": mod.W1_STR}
    assert manifest["location_window"] == {"start": mod.W0_STR, "end": mod.WL1_STR}
    assert manifest["record_counts"] == {
        "drivers": 2,
        "stints": 1,
        "laps": counts["laps.json"],
        "location": 2,
        "location_all": 8,
        "position": 2,
        "intervals": 1,
        "pit": 1,
        "race_control": 1,
    }


def test_files_are_sorted_compact_json_with_one_trailing_newline(excerpt):
    dest, _ = excerpt
    text = (dest / "pit.json").read_text(encoding="utf-8")
    assert text == '[{"date":"2026-05-24T20:30:20+00:00","driver_number":1,"tag":"in"}]\n'


def test_process_excerpt_writes_the_same_bytes_on_a_secondrun(tmp_path):
    src = capture(tmp_path)
    mod.process_excerpt(src, tmp_path / "a")
    mod.process_excerpt(src, tmp_path / "b")
    names = sorted(p.name for p in (tmp_path / "a").iterdir())
    assert names == sorted(p.name for p in (tmp_path / "b").iterdir())
    assert all((tmp_path / "a" / n).read_bytes() == (tmp_path / "b" / n).read_bytes() for n in names)


def test_parse_timestamp_assumes_utc_when_the_zone_is_missing():
    assert mod.parse_timestamp("2026-05-24T20:30:00") == mod.W0


def test_parse_timestamp_gives_none_for_none_and_empty():
    assert mod.parse_timestamp(None) is None
    assert mod.parse_timestamp("") is None


# --- command line ---


def test_parser_defaults_are_the_two_paths_used_before():
    args = mod.build_parser().parse_args([])
    assert args.source == Path("data/fixtures/1285_11291")
    assert args.dest == Path("src/pitwall/demo_data/1285_11291_excerpt")


def test_help_names_both_folders_and_every_exit_code(capsys):
    with pytest.raises(SystemExit) as info:
        mod.main(["--help"])
    out = " ".join(capsys.readouterr().out.split())
    assert info.value.code == 0
    assert "data/fixtures/1285_11291" in out
    assert "src/pitwall/demo_data/1285_11291_excerpt" in out
    for phrase in (
        "0 success",
        "1 internal error",
        "2 usage error",
        "3 source folder or one of its files cannot be read",
        "4 a stream count differs from its target",
        "5 excerpt size is not under 700000 bytes",
        "6 output folder cannot be read or written",
        "--dry-run build and check the excerpt and write nothing",
        "--verbose print the count of each stream and the size",
    ):
        assert phrase in out


def test_missing_source_prints_one_line_and_exits_3(tmp_path, capsys):
    code = run(tmp_path / "none", tmp_path / "out")
    captured = capsys.readouterr()
    assert code == mod.EXIT_SOURCE == 3
    assert captured.out == ""
    assert fail_line(captured.err) == f"source folder not found: {tmp_path / 'none'}"
    assert not (tmp_path / "out").exists()


def test_no_arguments_without_the_default_source_exits_3(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    code = mod.main([])
    assert code == 3
    assert fail_line(capsys.readouterr().err) == "source folder not found: data/fixtures/1285_11291"


def test_missing_stream_file_exits_3_and_names_the_file(tmp_path, capsys):
    src = capture(tmp_path)
    (src / "pit.json").unlink()
    assert run(src, tmp_path / "out") == 3
    expected = f"cannot read {src / 'pit.json'}: it is missing or is not a regular file"
    assert fail_line(capsys.readouterr().err) == expected


def test_invalid_json_in_a_stream_exits_3_with_the_cause(tmp_path, capsys):
    src = capture(tmp_path)
    (src / "laps.json").write_text("{not json", encoding="utf-8")
    assert run(src, tmp_path / "out") == 3
    cause = "Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"
    assert fail_line(capsys.readouterr().err) == f"cannot read {src / 'laps.json'}: {cause}"


NOT_A_LIST = "expected a list of JSON objects"


@pytest.mark.parametrize(
    ("filename", "content", "expected"),
    [
        ("laps.json", "{}", f"cannot read {{path}}: {NOT_A_LIST}"),
        ("laps.json", "[1]", f"cannot read {{path}}: {NOT_A_LIST}"),
        ("drivers.json", "5", f"cannot read {{path}}: {NOT_A_LIST}"),
        ("drivers.json", '{"a":1}', f"cannot read {{path}}: {NOT_A_LIST}"),
        ("pit.json", '[{"date":"zzz"}]', "cannot use pit.json: Invalid isoformat string: 'zzz'"),
        ("pit.json", '[{"date":5}]', "cannot use pit.json: Timestamp must be string or None"),
        (
            "location_all_raw.json",
            '[{"driver_number":1},{"driver_number":1,"date":"2026-05-24T20:30:00"}]',
            "cannot use location_all_raw.json: "
            "'<' not supported between instances of 'datetime.datetime' and 'NoneType'",
        ),
    ],
    ids=["laps-dict", "laps-int-item", "drivers-int", "drivers-dict", "bad-date", "number-date", "mixed-dates"],
)
def test_bad_input_exits_3_with_one_line_that_names_the_file(tmp_path, capsys, filename, content, expected):
    src = capture(tmp_path)
    (src / filename).write_text(content, encoding="utf-8")
    assert run(src, tmp_path / "out") == 3
    assert fail_line(capsys.readouterr().err) == expected.format(path=src / filename)


def test_a_fifo_with_a_stream_name_exits_3_without_blocking(tmp_path, capsys):
    src = capture(tmp_path)
    (src / "pit.json").unlink()
    os.mkfifo(src / "pit.json")
    assert run(src, tmp_path / "out") == 3
    expected = f"cannot read {src / 'pit.json'}: it is missing or is not a regular file"
    assert fail_line(capsys.readouterr().err) == expected


def test_destination_that_is_a_file_exits_6(tmp_path, capsys):
    dest = tmp_path / "out"
    dest.write_text("x", encoding="utf-8")
    assert run(capture(tmp_path), dest) == mod.EXIT_OUTPUT == 6
    assert fail_line(capsys.readouterr().err) == f"output path is a file, not a folder: {dest}"
    assert dest.read_text(encoding="utf-8") == "x"


def test_destination_under_a_regular_file_exits_6(tmp_path, capsys):
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    assert run(capture(tmp_path), blocker / "out") == 6
    assert fail_line(capsys.readouterr().err).startswith(f"cannot create {blocker}: ")
    assert blocker.read_text(encoding="utf-8") == "x"


def test_an_output_name_that_is_a_folder_exits_6_and_changes_no_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(mod, "TARGET_COUNTS", {"drivers.json": 2})
    dest = tmp_path / "out"
    (dest / "pit.json").mkdir(parents=True)
    (dest / "drivers.json").write_text("old", encoding="utf-8")
    assert run(capture(tmp_path), dest) == 6
    assert fail_line(capsys.readouterr().err) == f"output name is a folder, not a file: {dest / 'pit.json'}"
    assert (dest / "drivers.json").read_text(encoding="utf-8") == "old"
    assert (dest / "pit.json").is_dir()
    assert sorted(p.name for p in dest.iterdir()) == ["drivers.json", "pit.json"]


def test_counts_that_miss_the_targets_exit_4_and_leave_the_output_folder_as_it_was(tmp_path, capsys):
    dest = tmp_path / "out"
    dest.mkdir()
    (dest / "drivers.json").write_text("old", encoding="utf-8")
    (dest / "extra.txt").write_text("keep", encoding="utf-8")
    before = snapshot(dest)
    assert run(capture(tmp_path), dest) == mod.EXIT_COUNTS == 4
    expected = (
        "counts differ from the targets: drivers.json (target 22, actual 2), stints.json (target 56, actual 1), "
        "laps.json (target 38, actual 6), position.json (target 30, actual 2), "
        "intervals.json (target 272, actual 1), pit.json (target 2, actual 1), "
        "race_control.json (target 3, actual 1), location.json (target 567, actual 2), "
        "location_all.json (target 3300, actual 8)"
    )
    assert fail_line(capsys.readouterr().err) == expected
    assert snapshot(dest) == before


def test_size_at_the_limit_exits_5_and_leaves_the_output_folder_as_it_was(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(mod, "TARGET_COUNTS", {"drivers.json": 2})
    probe = tmp_path / "probe"
    mod.process_excerpt(capture(tmp_path), probe)
    size = sum(p.stat().st_size for p in probe.iterdir())
    monkeypatch.setattr(mod, "MAX_DIR_BYTES", size)
    dest = tmp_path / "out"
    dest.mkdir()
    (dest / "drivers.json").write_text("old", encoding="utf-8")
    before = snapshot(dest)
    assert run(tmp_path / "capture", dest) == mod.EXIT_SIZE == 5
    assert fail_line(capsys.readouterr().err) == f"size {size} bytes is not under the limit of {size} bytes"
    assert snapshot(dest) == before


def test_a_read_error_after_other_streams_leaves_the_output_folder_as_it_was(tmp_path, capsys):
    src = capture(tmp_path)
    (src / "location_all_raw.json").write_text("[", encoding="utf-8")
    dest = tmp_path / "out"
    dest.mkdir()
    (dest / "laps.json").write_text("old", encoding="utf-8")
    before = snapshot(dest)
    assert run(src, dest) == 3
    capsys.readouterr()
    assert snapshot(dest) == before


def test_a_link_in_the_output_folder_is_replaced_and_its_target_stays_unchanged(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(mod, "TARGET_COUNTS", {"drivers.json": 2})
    victim = tmp_path / "victim.txt"
    victim.write_text("do not touch", encoding="utf-8")
    dest = tmp_path / "out"
    dest.mkdir()
    (dest / "drivers.json").symlink_to(Path("..") / "victim.txt")
    assert run(capture(tmp_path), dest) == 0
    capsys.readouterr()
    assert victim.read_text(encoding="utf-8") == "do not touch"
    assert not (dest / "drivers.json").is_symlink()
    assert (dest / "drivers.json").is_file()
    assert tags(dest / "laps.json")[0] == "seed2"


def test_no_build_folder_stays_beside_the_output_folder_after_success_or_failure(tmp_path, monkeypatch, capsys):
    src = capture(tmp_path)
    before = sorted(p.name for p in tmp_path.iterdir())
    assert run(src, tmp_path / "out") == 4
    assert sorted(p.name for p in tmp_path.iterdir()) == before
    monkeypatch.setattr(mod, "TARGET_COUNTS", {"drivers.json": 2})
    assert run(src, tmp_path / "out") == 0
    capsys.readouterr()
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([*before, "out"])


def test_same_source_and_destination_exits_2_and_keeps_every_source_byte(tmp_path, capsys):
    src = capture(tmp_path)
    before = snapshot(src)
    with pytest.raises(SystemExit) as info:
        run(src, src)
    assert info.value.code == 2
    assert "must be different folders" in capsys.readouterr().err
    assert snapshot(src) == before


def test_a_destination_link_to_the_source_exits_2_and_keeps_every_source_byte(tmp_path, capsys):
    src = capture(tmp_path)
    link = tmp_path / "link"
    link.symlink_to(src, target_is_directory=True)
    before = snapshot(src)
    with pytest.raises(SystemExit) as info:
        run(src, link)
    assert info.value.code == 2
    capsys.readouterr()
    assert snapshot(src) == before


def test_matching_counts_print_one_line_per_stream_and_the_size_and_exit_0(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(mod, "TARGET_COUNTS", {"drivers.json": 2, "laps.json": 6})
    assert run(capture(tmp_path), tmp_path / "out", "--verbose") == 0
    captured = capsys.readouterr()
    size = sum(p.stat().st_size for p in (tmp_path / "out").iterdir())
    assert captured.err == ""
    assert captured.out.splitlines() == [
        "drivers.json: target 2, actual 2",
        "laps.json: target 6, actual 6",
        f"Total directory size: {size} bytes",
    ]


def test_directory_one_byte_under_the_limit_exits_0(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(mod, "TARGET_COUNTS", {"drivers.json": 2})
    probe = tmp_path / "probe"
    mod.process_excerpt(capture(tmp_path), probe)
    size = sum(p.stat().st_size for p in probe.iterdir())
    monkeypatch.setattr(mod, "MAX_DIR_BYTES", size + 1)
    assert run(tmp_path / "capture", tmp_path / "out") == 0
    capsys.readouterr()


def test_size_limit_is_700000_bytes():
    assert mod.MAX_DIR_BYTES == 700000


def test_bad_option_exits_2(capsys):
    with pytest.raises(SystemExit) as info:
        mod.main(["--nope"])
    assert info.value.code == 2
    capsys.readouterr()


def test_running_the_file_as_a_script_exits_with_the_code_of_main(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT)])
    with pytest.raises(SystemExit) as info:
        runpy.run_path(str(SCRIPT), run_name="__main__")
    assert info.value.code == 3
    fail_line(capsys.readouterr().err)


# --- guards: each one runs and gives its fixed text ---

BAD: Any = 5
TOO_MANY_FILTER: Any = [{}] * 100000
TOO_MANY_RAW: Any = [{}] * 200000
NOT_LIST = "records must be a list"
NOT_KEY = "date_key must be a string"


@pytest.mark.parametrize(
    ("call", "error", "text"),
    [
        (lambda: mod.parse_timestamp(BAD), TypeError, "Timestamp must be string or None"),
        (lambda: mod.filter_stream_by_window(BAD, "date", mod.W0, mod.W1), TypeError, NOT_LIST),
        (lambda: mod.filter_stream_by_window([], BAD, mod.W0, mod.W1), TypeError, NOT_KEY),
        (
            lambda: mod.filter_stream_by_window(TOO_MANY_FILTER, "date", mod.W0, mod.W1),
            ValueError,
            "Too many records to filter",
        ),
        (lambda: mod.get_seeded_records(BAD, "date", mod.W0, mod.W1), TypeError, NOT_LIST),
        (lambda: mod.get_seeded_records([], BAD, mod.W0, mod.W1), TypeError, NOT_KEY),
        (
            lambda: mod.get_seeded_records(TOO_MANY_FILTER, "date", mod.W0, mod.W1),
            ValueError,
            "Too many records to seed",
        ),
        (lambda: mod.select_location_all(BAD), TypeError, "raw_location_all must be a list"),
        (lambda: mod.select_location_all(TOO_MANY_RAW), ValueError, "Too many records in raw_location_all"),
        (lambda: mod.write_serialized(BAD, []), TypeError, "Path must be a Path object"),
    ],
    ids=[
        "timestamp-type",
        "filter-not-list",
        "filter-key",
        "filter-too-many",
        "seed-not-list",
        "seed-key",
        "seed-too-many",
        "location-not-list",
        "location-too-many",
        "write-path-type",
    ],
)
def test_guard_raises_its_fixed_text(call, error, text):
    with pytest.raises(error, match=re.escape(text)):
        call()


# --- select_stream: only data faults become a SourceError ---


def test_select_stream_passes_the_error_classes_of_the_script_through():
    def refuse() -> list[dict]:
        raise mod.CountsError("own error")  # noqa: TRY003 - test text

    with pytest.raises(mod.CountsError, match="own error"):
        mod.select_stream("x.json", refuse)


def test_select_stream_leaves_other_errors_with_their_traceback():
    def crash() -> list[dict]:
        return [[{}][1]]  # an IndexError, as from a bug in the script

    with pytest.raises(IndexError):
        mod.select_stream("x.json", crash)


# --- same folder under two spellings ---


def test_the_guard_agrees_with_the_volume_about_two_spellings_of_one_folder(tmp_path):
    first = tmp_path / "Capture"
    first.mkdir()
    second = tmp_path / "capture"
    assert mod.same_folder(first, second) == second.exists()


def test_the_guard_is_true_for_the_same_text_and_for_a_link_to_the_folder(tmp_path):
    folder = tmp_path / "folder"
    folder.mkdir()
    link = tmp_path / "link"
    link.symlink_to(folder, target_is_directory=True)
    assert mod.same_folder(folder, folder)
    assert mod.same_folder(folder, link)
    assert mod.same_folder(tmp_path / "x" / ".." / "folder", folder)


def test_the_guard_is_false_for_two_different_folders_and_for_a_missing_destination(tmp_path):
    one = tmp_path / "one"
    two = tmp_path / "two"
    one.mkdir()
    two.mkdir()
    assert not mod.same_folder(one, two)
    assert not mod.same_folder(one, tmp_path / "missing")


def test_two_spellings_of_the_capture_folder_never_change_a_source_byte(tmp_path, small_targets, capsys):
    src = capture(tmp_path)
    before = snapshot(src)
    try:
        code = mod.main(["--source", str(tmp_path / "Capture"), "--dest", str(src)])
    except SystemExit as stop:
        code = stop.code
    capsys.readouterr()
    assert code in (2, 3)
    assert snapshot(src) == before


# --- dry run ---


@pytest.fixture
def small_targets(monkeypatch):
    monkeypatch.setattr(mod, "TARGET_COUNTS", {"drivers.json": 2})


def test_dry_run_leaves_an_existing_output_folder_with_the_same_names_and_bytes(tmp_path, small_targets, capsys):
    dest = tmp_path / "out"
    dest.mkdir()
    (dest / "drivers.json").write_text("old", encoding="utf-8")
    (dest / "extra.txt").write_text("keep", encoding="utf-8")
    before = snapshot(dest)
    assert run(capture(tmp_path), dest, "--dry-run") == 0
    capsys.readouterr()
    assert snapshot(dest) == before


def test_dry_run_creates_nothing_beside_a_missing_output_folder(tmp_path, small_targets, capsys):
    parent = tmp_path / "parent"
    parent.mkdir()
    src = capture(tmp_path)
    assert run(src, parent / "sub" / "out", "--dry-run") == 0
    capsys.readouterr()
    assert list(parent.iterdir()) == []


def test_dry_run_builds_in_the_system_temporary_folder_and_removes_it(tmp_path, small_targets, monkeypatch, capsys):
    systmp = tmp_path / "systmp"
    systmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(systmp))
    built_in: list[Path] = []
    real = mod.process_excerpt

    def record(src_dir: Path, dest_dir: Path) -> dict[str, int]:
        built_in.append(dest_dir.parent)
        return real(src_dir, dest_dir)

    monkeypatch.setattr(mod, "process_excerpt", record)
    assert run(capture(tmp_path), tmp_path / "out", "--dry-run") == 0
    capsys.readouterr()
    assert built_in == [systmp]
    assert list(systmp.iterdir()) == []


def test_dry_run_still_exits_4_when_the_counts_miss(tmp_path, capsys):
    assert run(capture(tmp_path), tmp_path / "out", "--dry-run") == 4
    assert fail_line(capsys.readouterr().err).startswith("counts differ from the targets: ")
    assert not (tmp_path / "out").exists()


def test_dry_run_still_exits_5_when_the_size_is_over(tmp_path, small_targets, monkeypatch, capsys):
    monkeypatch.setattr(mod, "MAX_DIR_BYTES", 1)
    assert run(capture(tmp_path), tmp_path / "out", "--dry-run") == 5
    capsys.readouterr()
    assert not (tmp_path / "out").exists()


def test_dry_run_with_a_missing_source_exits_3(tmp_path, capsys):
    assert run(tmp_path / "none", tmp_path / "out", "--dry-run") == 3
    assert fail_line(capsys.readouterr().err) == f"source folder not found: {tmp_path / 'none'}"


def test_dry_run_keeps_the_same_folder_refusal(tmp_path, capsys):
    src = capture(tmp_path)
    with pytest.raises(SystemExit) as info:
        run(src, src, "--dry-run")
    assert info.value.code == 2
    capsys.readouterr()


def test_dry_run_refuses_an_output_path_that_is_a_file(tmp_path, small_targets, capsys):
    dest = tmp_path / "out"
    dest.write_text("x", encoding="utf-8")
    assert run(capture(tmp_path), dest, "--dry-run") == 6
    assert fail_line(capsys.readouterr().err) == f"output path is a file, not a folder: {dest}"
    assert dest.read_text(encoding="utf-8") == "x"


def test_dry_run_with_verbose_prints_the_counts_and_the_size(tmp_path, small_targets, capsys):
    assert run(capture(tmp_path), tmp_path / "out", "--dry-run", "--verbose") == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "drivers.json: target 2, actual 2"
    assert lines[-1].startswith("Total directory size: ")


# --- quiet success ---


def test_a_successful_run_prints_nothing_without_verbose(tmp_path, small_targets, capsys):
    assert run(capture(tmp_path), tmp_path / "out") == 0
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", "")
    assert (tmp_path / "out" / "manifest.json").is_file()


def test_a_failed_run_prints_nothing_to_stdout_without_verbose(tmp_path, capsys):
    assert run(capture(tmp_path), tmp_path / "out") == 4
    captured = capsys.readouterr()
    assert captured.out == ""
    assert len(captured.err.splitlines()) == 1


def test_verbose_prints_the_counts_before_a_failure_line(tmp_path, capsys):
    assert run(capture(tmp_path), tmp_path / "out", "--verbose") == 4
    captured = capsys.readouterr()
    assert "drivers.json: target 22, actual 2" in captured.out.splitlines()
    assert len(captured.err.splitlines()) == 1


# --- deep nesting and the text of a cause ---


def test_json_nested_too_deeply_exits_3_with_one_line_that_names_the_file(tmp_path, capsys):
    src = capture(tmp_path)
    (src / "laps.json").write_text(OPEN_LIST, encoding="utf-8")
    assert run(src, tmp_path / "out") == 3
    assert fail_line(capsys.readouterr().err).startswith(f"cannot read {src / 'laps.json'}: ")


def test_a_record_that_is_too_deep_to_write_is_a_source_error_and_makes_no_file(tmp_path):
    path = tmp_path / "laps.json"
    with pytest.raises(mod.SourceError) as info:
        mod.write_serialized(path, [{"note": too_deep_list()}])
    assert str(info.value).startswith("cannot use the records of laps.json: ")
    assert info.value.exit_code == 3
    assert not path.exists()


def test_a_long_cause_is_cut_to_200_characters(tmp_path, capsys):
    src = capture(tmp_path)
    (src / "pit.json").write_text(json.dumps([{"date": "z" * 3000}]), encoding="utf-8")
    assert run(src, tmp_path / "out") == 3
    line = fail_line(capsys.readouterr().err)
    prefix = "cannot use pit.json: "
    assert line.startswith(prefix + "Invalid isoformat string: ")
    assert len(line) - len(prefix) == 200


def test_a_cause_shows_each_character_that_is_not_printable_as_a_space():
    assert mod.cause_text(ValueError("a\x1b[31mb\x00 \x00c\ndé")) == "a [31mb c dé"
