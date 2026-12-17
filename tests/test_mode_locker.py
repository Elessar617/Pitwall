"""Tests for the Locker of tests/mode_locker.py: each lock has a guard that gives the mode back, also after a hard kill."""

import gc
import os
import re
import select
import signal
import stat
import subprocess
import sys
import warnings
from pathlib import Path

import pytest
from mode_locker import Locker

HOLDER = Path(__file__).with_name("lock_holder.py")
# The programs of the two test doubles. The guard of a test is a file that the Locker starts as it starts the real one.
# The failing guard writes one line to its standard error and exits 3. The message of restore holds that line.
FAILING_LINE = "failing guard: no mode back"
FAILING_GUARD = f"import sys\nprint({FAILING_LINE!r}, file=sys.stderr)\nraise SystemExit(3)\n"
# The stuck guard ends by itself 60 s after its start (SIGALRM), so no run leaves it for ever. It sets the default action of
# SIGALRM and unblocks SIGALRM first, because a child keeps the ignore of SIGALRM that its parent has (a parent that ignores
# it) and the signal mask of its parent (a parent that blocks it). The tests wait 0.5 s for it.
STUCK_GUARD = "import signal\nsignal.signal(signal.SIGALRM, signal.SIG_DFL)\nsignal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGALRM})\nsignal.alarm(60)\nsignal.pause()\n"
WAIT_SECONDS = 30
# The mode that each test folder has before the lock. It has group bits, so a guard that gives back a fixed 0o700 fails.
SAVED_MODE = 0o750
# The hard-kill test and the failing-guard test save a mode with four octal digits (the sticky bit), so a guard, a Locker or a
# restore that keeps three digits fails. The stuck-guard test saves COMPLEMENT_MODE, so a constant in restore fails one of the two.
STICKY_MODE = 0o1750
# The complement of STICKY_MODE: it clears the sticky bit, the owner write and search bits and the group read and search bits, and it
# sets the group write bit and the three other bits. Each of the 9 permission bits and the sticky bit is set in one of the two modes
# and clear in the other, except the owner read bit. That bit is set in both: pytest cannot delete an empty folder with no owner read
# bit, and a hard kill after restore leaves the saved mode. The restore test and the stuck-guard test save it, so a mask or an OR on
# the saved mode fails a test with the real guard and a test with a test double.
COMPLEMENT_MODE = 0o427
# A test double gives no mode back. The two tests that use one lock with a mode that keeps the owner bits, so a hard kill of the
# test run in the lock window leaves a folder that pytest can delete.
DOUBLE_LOCK_MODE = 0o700


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _folder(root: Path, name: str = "held", mode: int = SAVED_MODE) -> Path:
    folder = root / name
    folder.mkdir()
    folder.chmod(mode)  # the mode that a lock saves does not depend on the umask
    return folder


@pytest.fixture
def locker():
    changer = Locker()
    yield changer
    changer.restore()


def test_a_lock_starts_one_guard_in_a_session_of_its_own(tmp_path, locker):
    folder = _folder(tmp_path)
    locker.lock(folder, 0o000)
    (guard,) = locker.guards
    assert guard.poll() is None
    assert os.getpgid(guard.pid) == guard.pid != os.getpgid(0)
    assert os.getsid(guard.pid) == guard.pid != os.getsid(0)
    # The input pipe is the seam: the guard holds the mode until the test process closes it or dies.
    assert guard.stdin is not None and not guard.stdin.closed


@pytest.mark.parametrize("second", ["another-path", "the-same-path"])
def test_a_second_lock_raises_value_error_with_no_guard_and_no_mode_change(tmp_path, locker, second):
    first = _folder(tmp_path)
    locker.lock(first, 0o000)
    (guard,) = locker.guards
    target = _folder(tmp_path, "other") if second == "another-path" else first
    before = _mode(target)
    # A second guard that nobody waits for gives a ResourceWarning when its Popen object goes. The record shows it under
    # every warning filter, so this check does not depend on -W error.
    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter("always")
        with pytest.raises(
            ValueError, match=re.escape(f"the Locker holds one lock at a time, and {first} is locked already") + "$"
        ):
            locker.lock(target, 0o000)
        gc.collect()
    unwaited = [str(note.message) for note in seen if issubclass(note.category, ResourceWarning)]
    assert [text for text in unwaited if text.startswith("subprocess ")] == []
    assert _mode(target) == before
    assert locker.guards == (guard,)


def test_a_lock_of_a_relative_path_gives_the_guard_and_the_restore_an_absolute_path(tmp_path, locker):
    folder = _folder(tmp_path)
    relative = Path(os.path.relpath(folder))
    assert not relative.is_absolute()
    locker.lock(relative, 0o000)
    (guard,) = locker.guards
    assert isinstance(guard.args, list)
    assert Path(str(guard.args[3])).is_absolute()
    assert Path(str(guard.args[3])).samefile(folder)
    assert _mode(folder) == 0o000
    locker.restore()
    assert _mode(folder) == SAVED_MODE
    assert guard.returncode == 0


def test_restore_gives_the_mode_back_and_waits_for_the_guard(tmp_path, locker):
    folder = _folder(tmp_path, mode=COMPLEMENT_MODE)
    locker.lock(folder, 0o000)
    (guard,) = locker.guards
    assert _mode(folder) == 0o000
    locker.restore()
    assert _mode(folder) == COMPLEMENT_MODE
    assert guard.returncode == 0
    assert locker.guards == ()
    locker.restore()
    assert _mode(folder) == COMPLEMENT_MODE


def test_restore_fails_loud_when_the_guard_exits_with_an_error(tmp_path):
    guard = tmp_path / "failing_guard.py"
    guard.write_text(FAILING_GUARD, encoding="utf-8")
    folder = _folder(tmp_path, mode=STICKY_MODE)
    locker = Locker(guard=guard)
    locker.lock(folder, DOUBLE_LOCK_MODE)
    with pytest.raises(RuntimeError, match=re.escape(f"the lock guard of {folder} exited 3: {FAILING_LINE}") + "$"):
        locker.restore()
    assert _mode(folder) == STICKY_MODE


def test_restore_stops_a_guard_that_does_not_end_and_fails_loud(tmp_path):
    guard = tmp_path / "stuck_guard.py"
    guard.write_text(STUCK_GUARD, encoding="utf-8")
    folder = _folder(tmp_path, mode=COMPLEMENT_MODE)
    locker = Locker(guard=guard, wait_seconds=0.5)
    locker.lock(folder, DOUBLE_LOCK_MODE)
    (stuck,) = locker.guards
    with pytest.raises(
        RuntimeError,
        match=re.escape(f"the lock guard of {folder} did not end within 0.5 s") + "$",
    ):
        locker.restore()
    assert _mode(folder) == COMPLEMENT_MODE
    assert stuck.returncode == -signal.SIGKILL


def test_the_guard_gives_the_mode_back_after_a_hard_kill_of_the_lock_holder(tmp_path):
    folder = _folder(tmp_path, mode=STICKY_MODE)
    # The holder runs without -I, because it imports mode_locker from its own folder.
    command = [sys.executable, str(HOLDER), str(folder), "0"]
    # The holder has its own session, so killing its process group does not reach this test. The guard of the holder
    # inherits the pipe of its output, so the end of that pipe is the end of the holder and of its guard.
    holder = subprocess.Popen(  # noqa: S603 - fixed program
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    try:
        assert holder.stdout is not None
        ready, _, _ = select.select([holder.stdout], [], [], WAIT_SECONDS)
        first = holder.stdout.readline() if ready else b""
        locked = _mode(folder)
        os.killpg(holder.pid, signal.SIGKILL)
        rest, _ = holder.communicate(timeout=WAIT_SECONDS)
        after = _mode(folder)
    finally:
        folder.chmod(0o700)
        if holder.poll() is None:
            os.killpg(holder.pid, signal.SIGKILL)
        holder.wait()
        for pipe in (holder.stdin, holder.stdout):
            if pipe is not None:
                pipe.close()
    assert (first, locked) == (b"locked\n", 0o000)
    assert rest == b""
    assert holder.returncode == -signal.SIGKILL
    assert after == STICKY_MODE
