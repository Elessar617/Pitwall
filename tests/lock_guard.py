"""A guard that gives a saved mode back to a path when its standard input ends.

    python -I lock_guard.py PATH MODE

PATH is an absolute path. MODE is one to four octal digits. The test process holds the write end of the standard input of
this program and writes nothing to it. When that process ends, also by SIGKILL, the kernel closes the pipe, the read ends,
and the guard gives MODE back to PATH. Then pytest can delete the folder. The guard prints nothing when it works.

Exit codes: 0 the mode is back, or PATH is gone. 1 the mode cannot be given back (one line on standard error). 2 bad arguments.
Bound: one blocking read that ends with the input, and one chmod. There is no loop.
"""

import os
import re
import sys
from typing import Protocol

PREFIX = "lock_guard: "
MODE_TEXT = re.compile(r"[0-7]{1,4}")
EXIT_CHMOD, EXIT_USAGE = 1, 2


class Input(Protocol):
    def read(self) -> bytes: ...


def problem(argv: list[str]) -> str | None:
    """The reason why the command line is bad, or None when it is good."""
    if len(argv) != 2:
        return "usage: lock_guard.py PATH MODE (an absolute path and an octal mode)"
    path, text = argv
    if not os.path.isabs(path):
        return f"the path is not absolute: {path}"
    if not MODE_TEXT.fullmatch(text):
        return f"the mode is not one to four octal digits: {text}"
    return None


def give_back(path: str, mode: int, stream: Input) -> int:
    """Wait for the end of the stream, then give the mode back. The mode stays as it is until the stream ends."""
    stream.read()
    try:
        os.chmod(path, mode)
    except FileNotFoundError:
        # The test removed the path, so there is no mode to give back.
        return 0
    except OSError as error:
        print(f"{PREFIX}cannot give mode {mode:o} back to {path}: {error.strerror}", file=sys.stderr)
        return EXIT_CHMOD
    return 0


def main(argv: list[str], stream: Input) -> int:
    reason = problem(argv)
    if reason is not None:
        print(f"{PREFIX}{reason}", file=sys.stderr)
        return EXIT_USAGE
    return give_back(argv[0], int(argv[1], 8), stream)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], sys.stdin.buffer))
