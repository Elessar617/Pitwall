"""Helpers that the job programs share: stderr text, JSON rows on stdout, a safe open, a count check and a stdout guard.

A job program runs under `python -I`, so a module that it imports from this package must import the standard library
only. The scheduler and the refresh script use these six names, and a closed stdout or stderr never stops a run.
"""

import argparse
import contextlib
import json
import os
import re
import sys
from collections.abc import Callable
from typing import Any


def hide_closed_stdout() -> contextlib.AbstractContextManager[None]:
    """Return a context in which a closed `sys.stdout` is None, as Python sets it when descriptor 1 is closed at the start.

    argparse runs in this context. Python 3.14 asks stdout if it is a terminal while it builds a parser, and a closed
    stream raises ValueError there, before the first job. For None it asks nothing, and the help goes to stderr.
    After the context the stream is back, so `Output` meets the closed stream and marks the output as closed.
    """
    try:
        closed = getattr(sys.stdout, "closed", False)
    except ValueError:  # A detached stream cannot give its state, and it takes no text.
        closed = True
    return contextlib.redirect_stdout(None) if closed else contextlib.nullcontext()


def write_stderr(text: str) -> None:
    """Write text to stderr and flush it. Each stderr text of a job program goes through this function.

    Python sets `sys.stderr` to None when descriptor 2 is closed at the start, and `print` with a None file writes to
    stdout, so a None stderr gets no write here. A failed write or flush (OSError or ValueError) points the descriptor
    at the null device and returns, so the run goes on and its exit code does not change.
    """
    stream = sys.stderr
    if stream is None:
        return
    try:
        stream.write(text)
        stream.flush()
    except (OSError, ValueError):
        point_at_null_device(stream)


class Output:
    """The JSON rows of one run on stdout. A write that fails ends the rows, and the run goes on with its work.

    A closed pipe (`install | head`) or a closed stream must not leave a job loaded with no row, or stop the jobs
    after it. `main` makes one Output for each run, so no state outlives the run.
    """

    def __init__(self) -> None:
        self.failed = False

    def row(self, row: dict[str, Any]) -> None:
        """Write one row and flush it. A failed write or flush marks the output as closed, and later rows are dropped."""
        if self.failed:
            return
        text = json.dumps(row)
        # `sys.stdout` is read here and not at import, because a test or a caller can replace it.
        # Python sets it to None when descriptor 1 is closed at the start, and then no row can go out.
        stream = sys.stdout
        if stream is None:
            self.failed = True
            return
        try:
            stream.write(text + "\n")
            stream.flush()
        except (OSError, ValueError):  # BrokenPipeError is an OSError, and a closed stream raises ValueError.
            self.failed = True


def open_without_waiting(path: str, flags: int) -> int:
    """Open a file for `open()` with O_NONBLOCK, so a FIFO or a device in the agents folder cannot block `status`.

    The open of a FIFO ends at once, and a folder raises IsADirectoryError. A read of a FIFO raises no error: it gives
    b"" with no writer and None with an idle writer. The caller must check the kind of the file before it reads.
    """
    return os.open(path, flags | os.O_NONBLOCK)


def point_at_null_device(stream: object) -> None:
    """Point the descriptor of a stream at the null device, so the last flush of Python at exit cannot fail.

    The function handles these cases and no other:
    - A stream that is None, that has no `fileno` attribute, or whose `fileno()` raises OSError or ValueError.
      The stream has no descriptor to point, so the function does nothing.
    - `os.open` gives back the descriptor of the stream. That descriptor was closed and the null device holds it
      now, so it stays open (V4.3 rule 2).
    - `os.open`, `os.dup2` or `os.close` raises OSError, or `os.dup2` raises OverflowError. The act ends and it returns.
    A `fileno()` that gives no int makes `os.dup2` raise TypeError. The null descriptor closes first, and the error rises.
    """
    fileno = getattr(stream, "fileno", None)
    if fileno is None:
        return
    try:
        descriptor = fileno()
        null = os.open(os.devnull, os.O_WRONLY)
    except (OSError, ValueError):
        return
    if null == descriptor:
        return
    try:
        with contextlib.suppress(OSError, OverflowError):
            os.dup2(null, descriptor)
    finally:
        with contextlib.suppress(OSError):
            os.close(null)


def whole_number(low: int, high: int) -> Callable[[str], int]:
    """The argparse check of a count. It takes ASCII digits only, so no sign, no point and no other script."""
    message = f"must be a whole number from {low} to {high}"

    def parse(text: str) -> int:
        if re.fullmatch(r"[0-9]{1,4}", text) is None or not low <= int(text) <= high:
            raise argparse.ArgumentTypeError(message)
        return int(text)

    return parse
