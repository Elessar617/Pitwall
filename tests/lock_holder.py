"""A program that holds one lock of the Locker until something kills it. A test starts it and kills it.

    python lock_holder.py PATH MODE

It locks PATH with MODE (octal), prints `locked`, and then waits for the end of its standard input. The test never closes
that input, so the program lives until the test kills it. Bound: one lock and one blocking read.
"""

import sys
from pathlib import Path

from mode_locker import Locker


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: lock_holder.py PATH MODE", file=sys.stderr)
        return 2
    Locker().lock(Path(argv[0]), int(argv[1], 8))
    print("locked", flush=True)
    sys.stdin.buffer.read()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
