"""Tests for tests/lock_guard.py, the program that gives a saved mode back to a path when its input ends."""

import os
import signal
import stat
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import lock_guard
import pytest

GUARD = Path(lock_guard.__file__)
# Each wait below ends when the program ends. The program ends as soon as its input ends, and the tests close it at once.
WAIT_SECONDS = 30
# A pipe holds 64 KiB. A blocking write of 1 MiB can end only after the reader has read at least 960 KiB of it.
MEGABYTE = 1024 * 1024
# The two saved modes of the tests below complement each other on the sticky bit and on 8 of the 9 permission bits, so a guard that
# clears or sets one of these bits in the mode that it gives back fails a test. STICKY_MODE sets the sticky bit, the owner write and
# search bits and the group read and search bits. COMPLEMENT_MODE sets the group write bit and the three other bits. Both keep the
# owner read bit: pytest cannot delete a folder with no owner read bit, and a hard kill after the give-back leaves the saved mode.
STICKY_MODE = 0o1750
COMPLEMENT_MODE = 0o427

BAD_ARGUMENTS = {
    "no-arguments": [],
    "one-argument": ["/x"],
    "three-arguments": ["/x", "700", "700"],
    "relative-path": ["x", "700"],
    "mode-with-a-digit-8": ["/x", "8"],
    "mode-of-five-digits": ["/x", "10000"],
    "mode-below-zero": ["/x", "-1"],
    "mode-with-a-prefix": ["/x", "0o700"],
    "mode-with-an-underscore": ["/x", "7_0"],
    "empty-mode": ["/x", ""],
}


class _WatchedInput:
    """A stream that records the mode of a path at the moment the guard reads it, and then ends."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.modes: list[int] = []

    def read(self) -> bytes:
        self.modes.append(_mode(self.path))
        return b""


@contextmanager
def _within(seconds: int) -> Iterator[None]:
    """Stop a blocking call after the given seconds: the alarm raises TimeoutError in the main thread."""

    def expired(_signal: int, _frame: object) -> None:
        raise TimeoutError

    previous = signal.signal(signal.SIGALRM, expired)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def _write_all(descriptor: int, data: bytes) -> bool:
    """Write all the data with blocking writes, and say if the reader took it. A closed pipe gives False."""
    view = memoryview(data)
    sent = 0
    try:
        while sent < len(view):  # each write sends at least 1 byte, so this ends after len(data) writes at most
            sent += os.write(descriptor, view[sent:])
    except BrokenPipeError:
        return False
    return True


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _run(*argv: str) -> subprocess.CompletedProcess[bytes]:
    """Start the guard program with its input already closed, and wait for it."""
    command = [sys.executable, "-I", str(GUARD), *argv]
    return subprocess.run(command, input=b"", capture_output=True, timeout=WAIT_SECONDS, check=False)  # noqa: S603 - fixed program


def test_the_guard_keeps_the_mode_until_its_input_ends_and_then_gives_the_saved_mode_back(
    tmp_path,
):
    folder = tmp_path / "held"
    folder.mkdir()
    folder.chmod(0o500)
    watched = _WatchedInput(folder)
    try:
        code = lock_guard.main([str(folder), format(COMPLEMENT_MODE, "o")], watched)
        after = _mode(folder)
    finally:
        folder.chmod(0o700)
    assert code == 0
    assert watched.modes == [0o500]
    assert after == COMPLEMENT_MODE


def test_the_guard_program_gives_the_saved_mode_back_when_its_input_ends(tmp_path):
    folder = tmp_path / "held"
    folder.mkdir()
    folder.chmod(0o500)
    try:
        done = _run(str(folder), format(STICKY_MODE, "o"))
        after = _mode(folder)
    finally:
        folder.chmod(0o700)
    assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")
    assert after == STICKY_MODE


def test_the_guard_program_does_not_give_the_mode_back_before_it_has_read_its_input(
    tmp_path,
):
    folder = tmp_path / "held"
    folder.mkdir()
    folder.chmod(0o500)
    command = [sys.executable, "-I", str(GUARD), str(folder), "700"]
    guard = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)  # noqa: S603 - fixed program
    try:
        assert guard.stdin is not None
        # The write of 1 MiB ends only when the guard reads, and the guard reads only before it gives the mode back.
        with _within(WAIT_SECONDS):
            taken = _write_all(guard.stdin.fileno(), bytes(MEGABYTE))
        during = _mode(folder)
        out, err = guard.communicate(timeout=WAIT_SECONDS)
        after = _mode(folder)
    finally:
        folder.chmod(0o700)
        if guard.poll() is None:
            guard.kill()
            guard.communicate()
    assert (taken, during) == (True, 0o500)
    assert (guard.returncode, out, err, after) == (0, b"", b"", 0o700)


def test_the_guard_program_ends_with_no_output_when_the_path_is_gone(tmp_path):
    done = _run(str(tmp_path / "gone"), "700")
    assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")


def test_the_guard_program_reports_one_line_and_exits_1_when_the_mode_cannot_be_given_back(
    tmp_path,
):
    parent = tmp_path / "parent"
    parent.mkdir()
    parent.chmod(0o444)
    target = parent / "child"
    try:
        done = _run(str(target), "700")
    finally:
        parent.chmod(0o700)
    assert (done.returncode, done.stdout) == (1, b"")
    assert done.stderr.decode().splitlines() == [
        f"lock_guard: cannot give mode 700 back to {target}: Permission denied"
    ]


@pytest.mark.parametrize("argv", BAD_ARGUMENTS.values(), ids=BAD_ARGUMENTS.keys())
def test_the_guard_program_refuses_bad_arguments_with_one_line_and_exit_2(argv):
    done = _run(*argv)
    assert (done.returncode, done.stdout) == (2, b"")
    lines = done.stderr.decode().splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("lock_guard: ")
