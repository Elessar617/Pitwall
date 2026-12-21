"""Helpers for the job file on disk and the time of a job: the mode, the time fields, the atomic write and the capped read.

A job program runs under `python -I`, so this module imports the standard library and `pitwall.jobio` only.
"""

import os
import stat
import tempfile
from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

from pitwall.jobio import open_without_waiting

# launchd loaded the job files of the lab installer with this mode (the recordings of 2026-12-05 and 2026-12-06).
PLIST_MODE = 0o644
# A real job file has about 1 KB. `status` reads one byte more than this and refuses a longer file.
MAX_JOB_BYTES = 64 * 1024
# The four fields of StartCalendarInterval that `status` shows, each with its lowest and highest value (launchd's ranges).
TIME_FIELD_RANGES = (("Month", 1, 12), ("Day", 1, 31), ("Hour", 0, 23), ("Minute", 0, 59))


def replace_file(path: Path, payload: bytes, label: str) -> None:
    """Put the payload at the path in one step: write a scratch file, then rename it. A failure keeps the old file.

    The scheduler writes its job files with it, and three developer scripts write their --out file. launchd loads
    *.plist at login, so the half-written file has another suffix. The scratch file starts with mode 0600, and fchmod
    sets 0644 whatever the umask. fchmod takes the open file, because another user of the folder can put a link at its
    name. After an exception in the write, the close or the rename, also a KeyboardInterrupt, the function removes the
    scratch file. The file can stay after a hard kill, after a KeyboardInterrupt in mkstemp, or when the removal fails.
    """
    scratch: Path | None = None
    try:
        # Not NamedTemporaryFile: when its close fails (a full disk), Python 3.14 and later give a ResourceWarning.
        descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=f"{label}.", suffix=".scratch")
        scratch = Path(name)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            os.fchmod(descriptor, PLIST_MODE)
        scratch.replace(path)
    except BaseException:
        if scratch is not None:
            scratch.unlink(missing_ok=True)
        raise


def _is_whole(value: object) -> bool:
    """True for an int that is not a bool, because a bool is an int in Python."""
    return isinstance(value, int) and not isinstance(value, bool)


def time_fields_fit(when: dict[str, Any]) -> bool:
    """True when each time field is an int (not a bool) in its range. A missing field raises KeyError."""
    return all(_is_whole(when[key]) and low <= when[key] <= high for key, low, high in TIME_FIELD_RANGES)


def read_job_bytes(path: Path, limit: int) -> bytes | None:
    """The bytes of a job file, or None when the file holds more than `limit` bytes. A missing file raises FileNotFoundError.

    A job file is outside input, so one read takes at most limit + 1 bytes. The open never waits. A file that is not a
    regular file (a FIFO, a device) raises an OSError that names the path, and no byte is read. A read of a FIFO gives
    b"" with no writer, None with an idle writer, and the bytes of a writer, so the kind of the file is checked first.
    """
    with open(path, "rb", opener=open_without_waiting) as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise OSError(f"{path}: not a regular file")  # noqa: TRY003 - the message names the path
        data = handle.read(limit + 1)
    return data if len(data) <= limit else None


def can_run(python: str | Path, program: str | Path) -> bool:
    """True when launchd can start the program with the Python, by the facts of the disk that `status` can read.

    `runnable` is false for a path that is not absolute, for a Python or a program that is not a regular file, for a
    Python with no execute bit, for a program with no read bit, and for a path that the user cannot reach.
    `runnable` is false for a Python path or a program path that ends with `/` or `/.`.
    `os.path.isfile` follows a link, so a link to an executable file passes. A test of a bit comes after
    `os.path.isfile` of its path: `os.access` raises ValueError for a NUL byte, and `os.path.isfile` gives False for it.
    The caller gives the text of the job file with no change: a `Path` drops a trailing `/` and `/.`, and the stat of
    a file with that ending gives errno 20, so `os.path.isfile` gives False. Bound: four disk calls, no loop.
    """
    python_text, program_text = os.fspath(python), os.fspath(program)
    if not (os.path.isabs(python_text) and os.path.isabs(program_text)):
        return False
    # launchd starts the job as this user, so a path that this user cannot stat cannot start it: False is the true answer.
    # `os.path.isfile` gives False for each OSError and ValueError. `Path.is_file` of Python 3.13 raises OSError for
    # errno 13 and 63, and from Python 3.14 on it calls `os.path.isfile`.
    return (
        os.path.isfile(python_text)
        and os.access(python_text, os.X_OK)
        and os.path.isfile(program_text)
        and os.access(program_text, os.R_OK)
    )


def floor_minute(moment: datetime) -> datetime:
    """The moment with the seconds and the microseconds set to zero."""
    return moment.replace(second=0, microsecond=0)


def ceil_minute(moment: datetime) -> datetime:
    """The first whole minute at or after the moment."""
    floor = floor_minute(moment)
    return floor if floor == moment else floor + timedelta(minutes=1)


def calendar_interval(fire_at: datetime, tz: tzinfo | None = None) -> dict[str, int]:
    """The launchd start time. launchd reads it as local wall-clock time, so the date of the fire time sets the offset.

    At the end of daylight saving one hour of local time occurs two times. A fire time in the second occurrence gives the
    same fields as one hour before it. launchd fires at the first occurrence, so that job can start up to one hour early.
    The recorder then records the extra hour and stops at its UTC end time.
    """
    local = fire_at.astimezone(tz)
    return {"Month": local.month, "Day": local.day, "Hour": local.hour, "Minute": local.minute}
