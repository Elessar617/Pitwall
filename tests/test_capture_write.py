"""The capture script writes each file in one step. A failed write keeps the old file and gives exit code 4."""

import ast
import contextlib
import errno
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

import capture_openf1_session as cap
import pytest
from schedule_feed_fakes import locked_folder
from test_capture_network import END_LONG, STREAMS, FakeWorld, Handler, ok, reply, run
from test_script_out_paths import file_size_limit

SCRIPT = Path(cap.__file__)
FOLDER = "1285_11291"
FILES = [f"{name}.json" for name in (*STREAMS, "location", "manifest")]  # in the order of the writes
LIMIT = 1000  # bytes: less than each long file of these tests, and more than each short one before it
# About 200 KB, more than the file buffer of each Python version (at most 128 KiB). The write then fails while json.dump
# runs. The long manifest is shorter than the buffer, so its write fails when the file closes.
LONG_ROWS = [{"text": "x" * 1000, "n": n} for n in range(200)]

CANNOT_MAKE = {
    "a-file-has-the-name-of-the-folder": ("taken", errno.EEXIST),
    "the-root-is-a-file": ("file", errno.ENOTDIR),
    "the-root-is-a-locked-folder": ("locked", errno.EACCES),
}


class RowWithAStep(dict):
    """The row {"n": 1}. It runs a step in the middle of the write."""

    def __init__(self, step: Callable[[], object]) -> None:
        super().__init__(n=1)
        self.step = step

    def items(self):
        self.step()
        return super().items()


def press_ctrl_c() -> None:
    raise KeyboardInterrupt


def lock(folder: Path) -> None:
    folder.chmod(0o500)


def remove_the_scratch_file(folder: Path) -> None:
    (scratch,) = folder.glob("*.scratch")
    scratch.unlink()


# The step that makes the removal fail, and the files that then stay in the folder.
CANNOT_REMOVE = {
    "the-folder-is-locked": (lock, [".scratch"]),
    "the-scratch-file-is-gone": (remove_the_scratch_file, []),
}


@contextlib.contextmanager
def new_folder(folder: Path) -> Iterator[Path]:
    """Make the folder. It has its write bit again after the block, so pytest can delete it."""
    folder.mkdir()
    try:
        yield folder
    finally:
        folder.chmod(0o700)


def answers_with_a_long(name: str) -> Handler:
    """Return answers that make the file `name` longer than LIMIT."""
    if name == "manifest.json":  # The manifest holds one gap for each failed window.
        return lambda url, _i: reply(500) if "/location?" in url else None
    return lambda url, _i: ok(LONG_ROWS) if f"/{name.removesuffix('.json')}?" in url else None


def write_error(path: Path, cause: int) -> str:
    return f"Capture STOPPED: cannot write {path}: {os.strerror(cause)}"


@pytest.mark.parametrize("name", ["drivers.json", "race_control.json", "location.json", "manifest.json"])
def test_a_write_that_fails_in_the_middle_keeps_the_old_file_and_each_later_file(tmp_path, capsys, name):
    folder = tmp_path / FOLDER
    assert run(FakeWorld(), tmp_path, date_end=END_LONG) == 0
    before = {path.name: path.read_bytes() for path in folder.iterdir()}
    capsys.readouterr()

    with file_size_limit(LIMIT):
        code = run(FakeWorld(answers_with_a_long(name)), tmp_path, date_end=END_LONG)

    shown = capsys.readouterr()
    after = {path.name: path.read_bytes() for path in folder.iterdir()}
    assert (code, shown.out) == (4, "")
    assert shown.err.splitlines()[-1] == write_error(folder / name, errno.EFBIG)
    assert sorted(after) == sorted(FILES)
    for later in FILES[FILES.index(name) :]:
        assert after[later] == before[later], later


def test_a_failed_write_is_the_end_of_the_requests_and_leaves_no_part_of_a_file(tmp_path, capsys):
    world = FakeWorld(answers_with_a_long("drivers.json"))

    with file_size_limit(LIMIT):
        code = run(world, tmp_path)

    assert (code, len(world.calls)) == (4, 1)
    assert capsys.readouterr().err == write_error(tmp_path / FOLDER / "drivers.json", errno.EFBIG) + "\n"
    assert list((tmp_path / FOLDER).iterdir()) == []


@pytest.mark.parametrize(("root", "cause"), CANNOT_MAKE.values(), ids=CANNOT_MAKE.keys())
def test_no_request_goes_out_when_the_folder_cannot_be_made(tmp_path, capsys, root, cause):
    (tmp_path / "taken").mkdir()
    (tmp_path / "taken" / FOLDER).write_text("keep me\n", encoding="utf-8")
    (tmp_path / "file").write_text("keep me\n", encoding="utf-8")
    world = FakeWorld()

    with locked_folder(tmp_path / "locked"):
        code = run(world, tmp_path / root)

    shown = capsys.readouterr()
    assert (code, shown.out, world.calls) == (4, "", [])
    assert shown.err == write_error(tmp_path / root / FOLDER, cause) + "\n"


@pytest.mark.parametrize(
    ("value", "error"),
    [(RowWithAStep(press_ctrl_c), KeyboardInterrupt), (object(), TypeError)],
    ids=["an-interrupt", "a-value-that-json-does-not-know"],
)
def test_an_exception_in_the_middle_of_a_write_keeps_the_old_file(tmp_path, value, error):
    path = tmp_path / "laps.json"
    path.write_text("old\n", encoding="utf-8")

    with pytest.raises(error):
        cap.write_json(path, [{"n": 1}, value])

    assert [(entry.name, entry.read_text(encoding="utf-8")) for entry in tmp_path.iterdir()] == [("laps.json", "old\n")]


@pytest.mark.parametrize(("step", "left"), CANNOT_REMOVE.values(), ids=CANNOT_REMOVE.keys())
def test_a_failed_cleanup_does_not_hide_the_cause_of_a_failed_write(tmp_path, step, left):
    with new_folder(tmp_path / FOLDER) as folder, file_size_limit(LIMIT), pytest.raises(cap.WriteError) as caught:
        cap.write_json(folder / "laps.json", [RowWithAStep(lambda: step(folder)), *LONG_ROWS])

    assert str(caught.value) == f"cannot write {folder / 'laps.json'}: {os.strerror(errno.EFBIG)}"
    assert [path.suffix for path in folder.iterdir()] == left


@pytest.mark.parametrize(("step", "left"), CANNOT_REMOVE.values(), ids=CANNOT_REMOVE.keys())
def test_a_failed_cleanup_does_not_hide_an_interrupt(tmp_path, step, left):
    with new_folder(tmp_path / FOLDER) as folder, pytest.raises(KeyboardInterrupt):
        cap.write_json(folder / "laps.json", [RowWithAStep(lambda: step(folder)), RowWithAStep(press_ctrl_c)])

    assert [path.suffix for path in folder.iterdir()] == left


def test_a_full_disk_at_the_close_does_not_hide_an_interrupt(tmp_path):
    # The text fits into the file buffer, so its write comes at the close, after the interrupt.
    row = {"text": "x" * 2 * LIMIT}

    with file_size_limit(LIMIT), pytest.raises(KeyboardInterrupt):
        cap.write_json(tmp_path / "laps.json", [row, RowWithAStep(press_ctrl_c)])

    assert list(tmp_path.iterdir()) == []


def test_a_scratch_file_that_the_system_cannot_open_does_not_stay(tmp_path, monkeypatch):
    def no_memory(descriptor: int, *_args: object, **_kwargs: object) -> None:
        os.close(descriptor)  # The test leaves no file open.
        raise OSError(errno.ENOMEM, os.strerror(errno.ENOMEM))

    monkeypatch.setattr(os, "fdopen", no_memory)

    with pytest.raises(cap.WriteError, match=os.strerror(errno.ENOMEM)):
        cap.write_json(tmp_path / "laps.json", [])

    assert list(tmp_path.iterdir()) == []


def test_a_second_write_in_the_middle_of_the_first_one_damages_no_file(tmp_path):
    path = tmp_path / "laps.json"

    cap.write_json(path, [RowWithAStep(lambda: cap.write_json(path, LONG_ROWS))])

    assert [entry.name for entry in tmp_path.iterdir()] == [path.name]
    assert json.loads(path.read_text(encoding="utf-8")) == [{"n": 1}]


def test_an_old_file_with_no_write_bit_stays(tmp_path, capsys):
    laps = tmp_path / FOLDER / "laps.json"
    laps.parent.mkdir()
    laps.write_text("keep me\n", encoding="utf-8")
    laps.chmod(0o444)

    code = run(FakeWorld(), tmp_path)

    assert (code, capsys.readouterr().err) == (4, write_error(laps, errno.EACCES) + "\n")
    assert (laps.read_text(encoding="utf-8"), stat.S_IMODE(laps.stat().st_mode)) == ("keep me\n", 0o444)
    assert sorted(path.name for path in laps.parent.iterdir()) == ["drivers.json", "laps.json"]


def test_a_good_capture_replaces_each_old_file_with_json_that_each_user_can_read(tmp_path, monkeypatch):
    # A rename works only inside one volume, so no scratch file may go to the temporary folder of the system.
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "absent"))
    folder = tmp_path / FOLDER
    folder.mkdir()
    for name in FILES:
        (folder / name).write_text("old\n", encoding="utf-8")
    laps = [{"driver": "Pérez", "lap": 1, "gap": None}]

    assert run(FakeWorld(lambda url, _i: ok(laps) if "/laps?" in url else None), tmp_path) == 0

    assert sorted(path.name for path in folder.iterdir()) == sorted(FILES)
    assert [path.name for path in folder.iterdir() if path.read_bytes() == b"old\n"] == []
    assert {stat.S_IMODE(path.stat().st_mode) for path in folder.iterdir()} == {0o644}
    assert (folder / "laps.json").read_bytes() == (
        b'[\n  {\n    "driver": "P\\u00e9rez",\n    "lap": 1,\n    "gap": null\n  }\n]'
    )


def test_the_script_imports_only_the_standard_library():
    nodes = list(ast.walk(ast.parse(SCRIPT.read_text(encoding="utf-8"))))
    modules = {alias.name for node in nodes if isinstance(node, ast.Import) for alias in node.names}
    modules |= {node.module or "" for node in nodes if isinstance(node, ast.ImportFrom)}

    assert modules
    assert {module.split(".")[0] for module in modules} <= set(sys.stdlib_module_names)


def test_the_program_gives_one_line_and_exit_code_4_on_a_plain_python(tmp_path):
    program = tmp_path / "scripts" / SCRIPT.name
    program.parent.mkdir()
    shutil.copy(SCRIPT, program)
    (tmp_path / "data").write_text("keep me\n", encoding="utf-8")

    # No server listens at the proxy address. A wrong build that sends a request thus does not reach the network.
    result = subprocess.run(  # noqa: S603 - the command is a fixed list built in this test
        [sys.executable, "-I", "-S", str(program), "1285", "11291"],
        capture_output=True,
        text=True,
        timeout=60,
        env={"https_proxy": "http://127.0.0.1:9"},
    )

    folder = tmp_path / "data" / "fixtures" / FOLDER
    assert (result.returncode, result.stdout) == (4, "")
    assert result.stderr == write_error(folder, errno.ENOTDIR) + "\n"
