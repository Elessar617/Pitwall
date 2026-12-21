"""JSON texts that json.loads refuses with RecursionError, and a value that str refuses in the same way.

The test files import them from here, so each depth has one place.

Python 3.13 counts the levels, and refuses a text of about 10,000 levels. From Python 3.14 on, json.loads measures the
free C stack. With a stack of 16 MiB on macOS, it refuses a text from about 116,000 levels in 3.14.7, and from about
131,000 levels in 3.15.2. A stack of 8 MiB gives half of that. A text below that depth raises no RecursionError, so a
test that uses it does not reach the handler of that error.
"""

from typing import Any

# The most levels that fit in a track file (MAX_FILE_BYTES), which is the smallest size cap of the readers in these tests.
DEEP_LEVELS = 262_144
OPEN_LIST = "[" * DEEP_LEVELS
OPEN_OBJECT = '{"a":' * DEEP_LEVELS
CLOSED_LIST = OPEN_LIST + "]" * DEEP_LEVELS


def too_deep_list() -> list[Any]:
    """Return a list of DEEP_LEVELS levels. str, repr and json.dumps refuse it with RecursionError.

    A loop builds the list, so that a test can use it on Python 3.13 too. There json.loads refuses each text of such a
    depth. From Python 3.14 on, json.loads accepts more levels than str, so a JSON answer can hold a value that str
    cannot write.

    Use it in the main thread only. Python 3.13 does not measure the stack, so there str of this list stops the whole
    process in a thread with a stack of 2 MiB or less.
    """
    value: list[Any] = []
    # Bound: DEEP_LEVELS - 1 passes, one for each level around the innermost list.
    for _ in range(DEEP_LEVELS - 1):
        value = [value]
    return value
