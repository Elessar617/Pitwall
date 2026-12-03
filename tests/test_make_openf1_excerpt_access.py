"""Tests for the paths that scripts/make_openf1_excerpt.py cannot read. They use real mode bits."""

import os
import stat
from pathlib import Path

import make_openf1_excerpt as mod
import pytest
from excerpt_fakes import capture, fail_line, run, snapshot


class Locker:
    """Changes the mode of paths and puts every mode back."""

    def __init__(self) -> None:
        self._saved: list[tuple[Path, int]] = []

    def lock(self, path: Path, mode: int) -> None:
        self._saved.append((path, stat.S_IMODE(path.stat().st_mode)))
        path.chmod(mode)

    def restore(self) -> None:
        while self._saved:
            path, mode = self._saved.pop()
            path.chmod(mode)


@pytest.fixture
def locker(tmp_path):
    assert os.geteuid() != 0, "a root user ignores mode bits, so these tests cannot run as root"
    changer = Locker()
    yield changer
    changer.restore()


@pytest.fixture
def small_targets(monkeypatch):
    monkeypatch.setattr(mod, "TARGET_COUNTS", {"drivers.json": 2})


def _dest_with_file(root: Path, size: int = 100) -> Path:
    dest = root / "out"
    dest.mkdir()
    (dest / "extra.txt").write_text("x" * size, encoding="utf-8")
    return dest


# --- an output folder that cannot be read ---


@pytest.mark.parametrize("flags", [(), ("--dry-run",)], ids=["real", "dry-run"])
def test_a_file_of_the_output_folder_that_cannot_be_examined_exits_6(tmp_path, small_targets, locker, capsys, flags):
    dest = _dest_with_file(tmp_path)
    before = snapshot(dest)
    locker.lock(dest, 0o444)
    assert run(capture(tmp_path), dest, *flags) == mod.EXIT_OUTPUT == 6
    assert fail_line(capsys.readouterr().err).startswith(f"cannot read {dest / 'extra.txt'}: ")
    locker.restore()
    assert snapshot(dest) == before


@pytest.mark.parametrize("flags", [(), ("--dry-run",)], ids=["real", "dry-run"])
def test_an_output_folder_that_cannot_be_listed_is_not_counted_as_empty(tmp_path, small_targets, locker, capsys, flags):
    dest = _dest_with_file(tmp_path, size=5000)
    before = snapshot(dest)
    locker.lock(dest, 0o333)
    assert run(capture(tmp_path), dest, *flags) == 6
    assert fail_line(capsys.readouterr().err).startswith(f"cannot read {dest}: ")
    locker.restore()
    assert snapshot(dest) == before


def test_an_empty_output_folder_without_search_permission_exits_6_and_stays_empty(
    tmp_path, small_targets, locker, capsys
):
    dest = tmp_path / "out"
    dest.mkdir()
    locker.lock(dest, 0o444)
    assert run(capture(tmp_path), dest) == 6
    assert fail_line(capsys.readouterr().err).startswith(f"cannot read {dest / 'drivers.json'}: ")
    locker.restore()
    assert list(dest.iterdir()) == []


# --- a capture folder that cannot be read ---


@pytest.mark.parametrize("mode", [0o000, 0o444], ids=["no-access", "no-search"])
def test_a_capture_folder_that_cannot_be_examined_exits_3(tmp_path, locker, capsys, mode):
    src = capture(tmp_path)
    locker.lock(src, mode)
    assert run(src, tmp_path / "out") == mod.EXIT_SOURCE == 3
    assert fail_line(capsys.readouterr().err).startswith(f"cannot read {src / 'drivers.json'}: ")


# --- a parent folder that gives no search permission ---


def test_a_destination_below_a_locked_parent_exits_6_with_one_line(tmp_path, locker, capsys):
    src = capture(tmp_path)
    parent = tmp_path / "lock"
    (parent / "out").mkdir(parents=True)
    locker.lock(parent, 0o000)
    assert run(src, parent / "out") == 6
    assert fail_line(capsys.readouterr().err).startswith(f"cannot read {parent / 'out'}: ")


def test_a_source_below_a_locked_parent_exits_3_with_one_line(tmp_path, locker, capsys):
    parent = tmp_path / "lock"
    parent.mkdir()
    locker.lock(parent, 0o000)
    assert run(parent / "capture", tmp_path / "out") == 3
    assert fail_line(capsys.readouterr().err).startswith(f"cannot read {parent / 'capture'}: ")


# --- what the size counts ---


def test_a_folder_in_the_output_folder_adds_nothing_to_the_size(tmp_path, small_targets, capsys):
    src = capture(tmp_path)
    plain = tmp_path / "plain"
    with_folder = tmp_path / "with_folder"
    (with_folder / "sub").mkdir(parents=True)
    (with_folder / "sub" / "big.txt").write_text("x" * 5000, encoding="utf-8")
    plain.mkdir()
    assert run(src, plain, "--verbose") == 0
    plain_line = capsys.readouterr().out.splitlines()[-1]
    assert run(src, with_folder, "--verbose") == 0
    assert capsys.readouterr().out.splitlines()[-1] == plain_line


def test_a_failed_check_leaves_the_parent_folders_of_the_destination_empty(tmp_path, capsys):
    dest = tmp_path / "a" / "b" / "out"
    assert run(capture(tmp_path), dest) == 4
    capsys.readouterr()
    assert list((tmp_path / "a" / "b").iterdir()) == []


# --- what is at a path ---


def test_a_link_to_a_folder_at_an_output_name_is_replaced_by_the_file(tmp_path, small_targets, capsys):
    target = tmp_path / "elsewhere"
    target.mkdir()
    dest = tmp_path / "out"
    dest.mkdir()
    (dest / "drivers.json").symlink_to(target, target_is_directory=True)
    assert run(capture(tmp_path), dest) == 0
    capsys.readouterr()
    assert (dest / "drivers.json").is_file()
    assert not (dest / "drivers.json").is_symlink()
    assert list(target.iterdir()) == []


def test_a_source_that_is_a_regular_file_is_not_a_source_folder(tmp_path, capsys):
    source = tmp_path / "capture-file"
    source.write_text("x", encoding="utf-8")
    assert run(source, tmp_path / "out") == 3
    assert fail_line(capsys.readouterr().err) == f"source folder not found: {source}"


def test_publishing_from_a_source_below_a_locked_parent_is_a_source_error(tmp_path, locker):
    parent = tmp_path / "lock"
    parent.mkdir()
    locker.lock(parent, 0o000)
    with pytest.raises(mod.SourceError) as info:
        mod.publish_excerpt(parent / "capture", tmp_path / "out")
    assert str(info.value).startswith(f"cannot read {parent / 'capture'}: ")
