"""A program that holds one lock of the Locker until something kills it. A test starts it and kills it.

    python lock_holder.py PATH MODE

It locks PATH with MODE (octal), writes 1 MiB into the input of the guard, prints `locked`, and then waits for the end of
its standard input. The test never closes that input, so the program lives until the test kills it.
Bound: one lock, one write of 1 MiB and one blocking read.
"""

import sys
from pathlib import Path

from mode_locker import Locker

# A pipe holds 64 KiB. A blocking write of 1 MiB ends only after the guard has read at least 960 KiB of it, so the line
# `locked` shows that the guard reads a pipe that this program keeps open.
MEGABYTE = 1024 * 1024


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: lock_holder.py PATH MODE", file=sys.stderr)
        return 2
    locker = Locker()
    locker.lock(Path(argv[0]), int(argv[1], 8))
    (guard,) = locker.guards
    if guard.stdin is None:
        print("lock_holder: the guard has no input pipe", file=sys.stderr)
        return 1
    guard.stdin.write(bytes(MEGABYTE))
    guard.stdin.flush()
    print("locked", flush=True)
    sys.stdin.buffer.read()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
