"""Tests for the output folder of scripts/make_openf1_excerpt.py: size, moves and build folders."""

import os
import tempfile
from pathlib import Path

import make_openf1_excerpt as mod
import pytest
from excerpt_fakes import capture, fail_line, run, snapshot


@pytest.fixture
def small_targets(monkeypatch):
    monkeypatch.setattr(mod, "TARGET_COUNTS", {"drivers.json": 2})


def _built_size(root: Path) -> int:
    probe = root / "probe"
    mod.process_excerpt(capture(root), probe)
    return sum(p.stat().st_size for p in probe.iterdir())


def _dest_with_extra(root: Path, extra_bytes: int) -> Path:
    dest = root / "out"
    dest.mkdir()
    (dest / "drivers.json").write_text("old", encoding="utf-8")
    (dest / "extra.txt").write_text("x" * extra_bytes, encoding="utf-8")
    return dest


# --- the size counts what the output folder will hold ---


def test_a_file_of_the_output_folder_that_stays_counts_toward_the_size(tmp_path, small_targets, monkeypatch, capsys):
    built = _built_size(tmp_path)
    monkeypatch.setattr(mod, "MAX_DIR_BYTES", built + 50)
    dest = _dest_with_extra(tmp_path, 100)
    before = snapshot(dest)
    assert run(tmp_path / "capture", dest) == mod.EXIT_SIZE == 5
    assert (
        fail_line(capsys.readouterr().err) == f"size {built + 100} bytes is not under the limit of {built + 50} bytes"
    )
    assert snapshot(dest) == before


def test_a_dry_run_counts_the_same_files_and_writes_nothing(tmp_path, small_targets, monkeypatch, capsys):
    built = _built_size(tmp_path)
    monkeypatch.setattr(mod, "MAX_DIR_BYTES", built + 50)
    dest = _dest_with_extra(tmp_path, 100)
    before = snapshot(dest)
    assert run(tmp_path / "capture", dest, "--dry-run") == 5
    capsys.readouterr()
    assert snapshot(dest) == before


def test_a_file_that_the_install_replaces_is_not_counted_twice(tmp_path, small_targets, monkeypatch, capsys):
    built = _built_size(tmp_path)
    monkeypatch.setattr(mod, "MAX_DIR_BYTES", built + 1)
    dest = tmp_path / "out"
    dest.mkdir()
    (dest / "drivers.json").write_text("old" * 20, encoding="utf-8")
    assert run(tmp_path / "capture", dest) == 0
    capsys.readouterr()


def test_verbose_prints_the_size_of_the_built_files_plus_the_files_that_stay(tmp_path, small_targets, capsys):
    built = _built_size(tmp_path)
    dest = _dest_with_extra(tmp_path, 100)
    assert run(tmp_path / "capture", dest, "--verbose") == 0
    assert capsys.readouterr().out.splitlines()[-1] == f"Total directory size: {built + 100} bytes"


def test_a_link_in_the_output_folder_that_stays_does_not_count_toward_the_size(tmp_path, small_targets, capsys):
    built = _built_size(tmp_path)
    dest = tmp_path / "out"
    dest.mkdir()
    big = tmp_path / "big.txt"
    big.write_text("x" * 500, encoding="utf-8")
    (dest / "link.txt").symlink_to(big)
    assert run(tmp_path / "capture", dest, "--verbose") == 0
    assert capsys.readouterr().out.splitlines()[-1] == f"Total directory size: {built} bytes"


# --- a failure in the middle of the moves ---


def test_a_failed_second_move_exits_6_and_keeps_the_first_move(tmp_path, small_targets, monkeypatch, capsys):
    dest = tmp_path / "out"
    dest.mkdir()
    for name in ("drivers.json", "intervals.json", "laps.json"):
        (dest / name).write_text("old", encoding="utf-8")
    real_replace = os.replace
    moved: list[str] = []

    def flaky(source, target):
        moved.append(Path(target).name)
        if len(moved) == 2:
            raise PermissionError("denied")
        real_replace(source, target)

    monkeypatch.setattr(mod.os, "replace", flaky)
    src = capture(tmp_path)
    before = sorted(p.name for p in tmp_path.iterdir())
    assert run(src, dest) == 6
    assert fail_line(capsys.readouterr().err) == f"cannot write {dest / 'intervals.json'}: denied"
    assert moved == ["drivers.json", "intervals.json"]
    assert (dest / "drivers.json").read_text(encoding="utf-8").startswith("[")
    assert (dest / "intervals.json").read_text(encoding="utf-8") == "old"
    assert (dest / "laps.json").read_text(encoding="utf-8") == "old"
    assert sorted(p.name for p in dest.iterdir()) == ["drivers.json", "intervals.json", "laps.json"]
    assert sorted(p.name for p in tmp_path.iterdir()) == before


# --- the two write failures that no mock is needed for ---


def test_write_serialized_under_a_missing_folder_is_an_output_error(tmp_path):
    path = tmp_path / "missing" / "x.json"
    with pytest.raises(mod.OutputError) as info:
        mod.write_serialized(path, [])
    assert str(info.value).startswith(f"cannot write {path}: ")
    assert info.value.exit_code == 6


def test_make_build_dir_under_a_missing_folder_is_an_output_error(tmp_path):
    missing = tmp_path / "missing"
    with pytest.raises(mod.OutputError) as info:
        mod.make_build_dir(missing)
    assert str(info.value).startswith(f"cannot create a build folder in {missing}: ")
    assert info.value.exit_code == 6


def test_a_dry_run_with_a_missing_system_temporary_folder_exits_6(tmp_path, small_targets, monkeypatch, capsys):
    missing = tmp_path / "no-systmp"
    monkeypatch.setattr(tempfile, "tempdir", str(missing))
    assert run(capture(tmp_path), tmp_path / "out", "--dry-run") == 6
    assert fail_line(capsys.readouterr().err).startswith(f"cannot create a build folder in {missing}: ")
