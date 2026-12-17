"""Changes the mode of paths with real mode bits, and puts every mode back, also after a hard kill of the test process."""

import stat
import subprocess
import sys
from pathlib import Path

GUARD = Path(__file__).with_name("lock_guard.py")
# The guard ends as soon as its input ends, so this wait is a bound for a stuck guard, not a delay.
GUARD_WAIT_SECONDS = 30.0


class Locker:
    """Changes the mode of paths and puts every mode back.

    Each lock starts a guard process (tests/lock_guard.py) before the mode changes. The guard gives the saved mode back when
    the test process ends, also by SIGKILL, because the kernel then closes the pipe that the guard reads. Without it a folder
    with no owner read bit stays, and pytest cannot delete it. A child of the test process that holds the write end of that
    pipe (a fork with no exec) delays the guard until the child ends.

    One lock at a time: a second `lock` before `restore` raises ValueError, because the guards of two locks of one path give
    the modes back in an order that the kernel picks. A link at the path is followed, as in the class before the guard.
    """

    def __init__(self, guard: Path = GUARD, wait_seconds: float = GUARD_WAIT_SECONDS) -> None:
        self._guard = guard
        self._wait_seconds = wait_seconds
        self._saved: list[tuple[Path, int, subprocess.Popen[bytes]]] = []

    @property
    def guards(self) -> tuple[subprocess.Popen[bytes], ...]:
        """The guard processes of the locks that are not restored yet."""
        return tuple(guard for _, _, guard in self._saved)

    def lock(self, path: Path, mode: int) -> None:
        if self._saved:
            held = self._saved[0][0]
            raise ValueError(f"the Locker holds one lock at a time, and {held} is locked already")  # noqa: TRY003 - one message
        # The guard exits 2 for a relative path, and the lock would then have no guard. The guard and restore use this path.
        path = path.absolute()
        saved = stat.S_IMODE(path.stat().st_mode)
        # A new session keeps the guard alive when something stops the process group of the test run.
        guard = subprocess.Popen(  # noqa: S603 - fixed program, and its arguments are a path and an octal number
            [sys.executable, "-I", str(self._guard), str(path), format(saved, "o")],
            stdin=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        # The guard is on the list before the chmod, so restore ends it also when the chmod fails.
        self._saved.append((path, saved, guard))
        path.chmod(mode)

    def restore(self) -> None:
        while self._saved:
            path, mode, guard = self._saved.pop()
            try:
                path.chmod(mode)
            finally:
                self._end(guard, path)

    def _end(self, guard: subprocess.Popen[bytes], path: Path) -> None:
        """Close the input of the guard, and wait for it. A guard that does not end is stopped, and the wait fails."""
        try:
            _, error = guard.communicate(timeout=self._wait_seconds)
        except subprocess.TimeoutExpired:
            guard.kill()
            guard.communicate()
            raise RuntimeError(f"the lock guard of {path} did not end within {self._wait_seconds} s") from None  # noqa: TRY003 - one message
        if guard.returncode != 0:
            raise RuntimeError(f"the lock guard of {path} exited {guard.returncode}: {error.decode().strip()}")  # noqa: TRY003 - one message
