"""JSON texts that json.loads refuses with RecursionError, held once for the test files that import them.

Python 3.13 counts the levels, and refuses a text of about 10,000 levels. From Python 3.14 on, json.loads measures the
free C stack. With a stack of 16 MiB on macOS, it refuses a text from about 116,000 levels in 3.14.7, and from about
131,000 levels in 3.15.2. A stack of 8 MiB gives half of that. A text below that depth raises no RecursionError, so a
test that uses it does not reach the handler of that error.
"""

# The most levels that fit in a track file (MAX_FILE_BYTES), which is the smallest size cap of the readers in these tests.
DEEP_LEVELS = 262_144
OPEN_LIST = "[" * DEEP_LEVELS
OPEN_OBJECT = '{"a":' * DEEP_LEVELS
CLOSED_LIST = OPEN_LIST + "]" * DEEP_LEVELS
