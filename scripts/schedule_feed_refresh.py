#!/usr/bin/env python3
"""Install one launchd job, the refresh job. The job runs `schedule_feed_recorder.py install` every 3 hours.

    uv run python scripts/schedule_feed_refresh.py install            # install the refresh job, and run it at once
    uv run python scripts/schedule_feed_refresh.py install --dry-run  # show the job, change nothing
    uv run python scripts/schedule_feed_refresh.py status
    uv run python scripts/schedule_feed_refresh.py selftest           # prove that a launchd job can load a recorder job
    uv run python scripts/schedule_feed_refresh.py uninstall

The refresh job is a launchd user agent that runs at 00:00, 03:00 and so on, and at each login. Each run installs the
recorder jobs of the next 7 days, so no person runs `schedule_feed_recorder.py install` before a race weekend.
A launch agent runs only while its user is logged in. The job runs the scheduler under `python -I`, and this script is
not a job program: it imports the scheduler as a sibling module, so run it without `-I`.

Each command prints one JSON line for each job on stdout. The logs of the jobs go to data/live-validation/feed/logs.
Exit codes:

    0 done, 1 launchd refused a job or a job file could not be stored or deleted or `status` found no job or a bad job, 2 usage, 70 internal error, 74 the output closed before all rows printed

Only the owner runs this script on a Mac. A test never runs launchctl or caffeinate.
"""

import argparse
import os
import plistlib
import stat
import sys
import traceback
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NoReturn
from xml.parsers.expat import ExpatError

import schedule_feed_recorder as sched

from pitwall.jobfile import MAX_JOB_BYTES, TIME_FIELD_RANGES, can_run, read_job_bytes

PROGRAM = "schedule_feed_refresh"
EXIT_CODES_TEXT = (
    "0 done, 1 launchd refused a job or a job file could not be stored or deleted or `status` found no job or a bad job, "
    "2 usage, 70 internal error, 74 the output closed before all rows printed"
)
REFRESH_LABEL = "dev.pitwall.feed-refresh"
SELFTEST_LABEL = "dev.pitwall.feed-refresh.selftest"
# Bound: at most 8 calendar runs each day, plus one run for each login and each bootstrap. No entry is in hour 1 or 2,
# where a change of daylight saving can skip or repeat a run.
RUN_HOURS = (0, 3, 6, 9, 12, 15, 18, 21)
RUN_MINUTE = 0
# The window of each run: the scheduler plans at most `sched.MAX_JOBS` jobs for it. Not `sched.DEFAULT_DAYS`, so a change
# of that default does not change the job.
REFRESH_DAYS = 7
RUNS_LOCAL = [f"{hour:02d}:{RUN_MINUTE:02d}" for hour in RUN_HOURS]
# The err log keeps no stdout: the rows of `unchanged` jobs would fill the file at 8 or more runs each day.
NO_STDOUT = "/dev/null"
PROGRAM_ITEMS = 8
# A job file is outside input, so `status` takes each of these time fields as an int in its range.
RUN_FIELD_RANGES = tuple(item for item in TIME_FIELD_RANGES if item[0] in ("Hour", "Minute"))
UNREADABLE = "unreadable property list"
NOT_INSTALLED = "not installed"
REPAIR = f"repair the cause and run `uv run python scripts/{PROGRAM}.py uninstall`"
# Everything that a job file of the wrong shape can raise. A binary list of deeply nested arrays raises RecursionError.
FILE_ERRORS = (OSError, ValueError, ExpatError, KeyError, TypeError, RecursionError)


def _say(text: str) -> None:
    """Write one line to stderr, in the form of each message of this script."""
    sched.write_stderr(f"{PROGRAM}: {text}\n")


def _scheduler(host: sched.Host) -> Path:
    return host.repo / "scripts" / "schedule_feed_recorder.py"


def _log_path(host: sched.Host, label: str, stream: str) -> str:
    return str(host.log_dir / f"{label}.{stream}.log")


def build_plist(host: sched.Host) -> dict[str, Any]:
    """The property list of the refresh job. It has no `LaunchOnlyOnce`, because the job runs many times."""
    return {
        "Label": REFRESH_LABEL,
        "ProgramArguments": [
            sched.CAFFEINATE,
            "-is",
            str(host.python),
            "-I",
            str(_scheduler(host)),
            "install",
            "--days",
            str(REFRESH_DAYS),
        ],
        "StartCalendarInterval": [{"Hour": hour, "Minute": RUN_MINUTE} for hour in RUN_HOURS],
        "RunAtLoad": True,
        "WorkingDirectory": str(host.repo),
        "StandardOutPath": NO_STDOUT,
        "StandardErrorPath": _log_path(host, REFRESH_LABEL, "err"),
        "KeepAlive": False,
    }


def build_selftest_plist(host: sched.Host, minutes: int) -> dict[str, Any]:
    """The property list of the selftest job: one run at the load, which installs the recorder selftest job."""
    return {
        "Label": SELFTEST_LABEL,
        "ProgramArguments": [
            sched.CAFFEINATE,
            "-is",
            str(host.python),
            "-I",
            str(_scheduler(host)),
            "selftest",
            "--in-minutes",
            str(minutes),
        ],
        "RunAtLoad": True,
        "LaunchOnlyOnce": True,
        "WorkingDirectory": str(host.repo),
        "StandardOutPath": _log_path(host, SELFTEST_LABEL, "out"),
        "StandardErrorPath": _log_path(host, SELFTEST_LABEL, "err"),
        "KeepAlive": False,
    }


def _render(label: str, plist: dict[str, Any]) -> bytes:
    """The bytes of a property list, or a PlistError that names the job."""
    try:
        return plistlib.dumps(plist)
    except (TypeError, ValueError, OverflowError) as exc:
        raise sched.PlistError(f"{label} cannot be stored in a property list: {exc}") from exc  # noqa: TRY003 - names the job


def _check_checkout(host: sched.Host) -> None:
    """Refuse a checkout that cannot run the job. Bound: one pass over two paths, the Python first."""
    problems = (
        (host.python, f"no project Python at {host.python}, run `uv sync` in the checkout"),
        (_scheduler(host), f"no scheduler at {_scheduler(host)}, the checkout is incomplete"),
    )
    for path, text in problems:
        # Not `Path.exists`: in Python 3.13 it raises PermissionError for a path that the user cannot reach.
        if not os.path.exists(path):
            raise sched.UsageError(text)


def cmd_install(env: sched.Env, args: argparse.Namespace, out: sched.Output) -> int:
    """Install the refresh job, or show it. The first run starts when the job loads."""
    payload = _render(REFRESH_LABEL, build_plist(env.host))
    if not args.dry_run:
        _check_checkout(env.host)
    action = "would-install" if args.dry_run else sched.install_job(env, REFRESH_LABEL, payload)
    out.row({"action": action, "label": REFRESH_LABEL, "runs_local": RUNS_LOCAL})
    return sched.EXIT_DONE


def cmd_selftest(env: sched.Env, args: argparse.Namespace, out: sched.Output) -> int:
    """Load a one-time job that runs the scheduler selftest from inside launchd, and delete its file at once.

    On macOS 27.0.1, launchd removes a `LaunchOnlyOnce` job right after its one run and logs
    "service only configured to run once, removing". The file is gone by then, so no later login loads the job.
    Another launchd version can keep the job. Then `uninstall` removes it. The `uninstall_job` call comes first:
    a file that an earlier failed delete left would else keep an idle job with the same bytes.
    """
    host = env.host
    job_file = host.plist_path(SELFTEST_LABEL)
    payload = _render(SELFTEST_LABEL, build_selftest_plist(host, args.in_minutes))
    action = "would-install"
    if not args.dry_run:
        _check_checkout(host)
        try:
            sched.uninstall_job(env, SELFTEST_LABEL)
        except OSError as exc:
            raise sched.ScheduleError(  # noqa: TRY003 - names the job and the command that puts it right
                f"cannot remove the old job of {SELFTEST_LABEL}: {exc}, the file is {job_file}, {REPAIR}"
            ) from exc
        action = sched.install_job(env, SELFTEST_LABEL, payload)
        try:
            job_file.unlink(missing_ok=True)
        except OSError as exc:
            raise sched.ScheduleError(  # noqa: TRY003 - names the job and the command that puts it right
                f"cannot delete the file of {SELFTEST_LABEL}: {exc}, the file is {job_file}, {REPAIR}"
            ) from exc
    out.row(
        {
            "action": action,
            "label": SELFTEST_LABEL,
            "in_minutes": args.in_minutes,
            "out_log": _log_path(host, SELFTEST_LABEL, "out"),
            "err_log": _log_path(host, SELFTEST_LABEL, "err"),
        }
    )
    return sched.EXIT_DONE


def cmd_uninstall(env: sched.Env, args: argparse.Namespace, out: sched.Output) -> int:
    """Remove the refresh job first, then the selftest job. A failed label does not stop the other.

    The refresh job goes first, because a live refresh job plans new recorder jobs at its next run.
    """
    failed = False
    for label in (REFRESH_LABEL, SELFTEST_LABEL):
        try:
            action = "would-remove" if args.dry_run else sched.uninstall_job(env, label)
        except (sched.LaunchdError, OSError) as exc:
            _say(f"{label}: {exc}")
            failed = True
            continue
        out.row({"action": action, "label": label})
    return sched.EXIT_LAUNCHD if failed else sched.EXIT_DONE


def _run_fits(item: dict[str, Any]) -> bool:
    """True when each time field is an int (not a bool) in its range. A missing field raises KeyError."""
    return all(type(item[key]) is int and low <= item[key] <= high for key, low, high in RUN_FIELD_RANGES)


def _can_open_err_log(log: str | Path) -> bool:
    """True when launchd can open the err log for writing, by the facts of the disk that `status` can read.

    The err log is absolute, and it is a regular file that the user can write, or no file has its name and its folder is
    a folder that the user can write and search. A relative path proves nothing: its meaning depends on the folder where
    `status` runs, and an empty text is not absolute. Bound: one stat, one `os.path.lexists` and one `os.access`, no loop.
    """
    text = os.fspath(log)
    # The caller gives the text of the job file, because a `Path` and its `parent` drop a trailing `/` and `/.`. The stat
    # of the text and `os.path.dirname` of it keep the ending, so an open that fails with it (errno 2, errno 20) gives False.
    if not os.path.isabs(text):
        return False
    try:
        mode = os.stat(text).st_mode
    except FileNotFoundError:
        # A link with no target is a file with this name, and the open of it fails or makes the target. Do not resolve it:
        # `os.path.realpath` drops a `/` that the target can end with, and the rule would give True for an open that fails.
        if os.path.lexists(text):
            return False
        # No file has this name, so launchd makes it. The stat found the folder searchable, so the write bit is left.
        # A missing folder gives False.
        return os.access(os.path.dirname(text), os.W_OK)
    except (OSError, ValueError):
        # A NUL byte (ValueError), a name above the limit (errno 63), a part that is no folder (errno 20) and a part with
        # no search bit (errno 13) each mean that the user cannot open the file, and launchd runs as this user.
        return False
    return stat.S_ISREG(mode) and os.access(text, os.W_OK)


def _is_runnable(python: str | Path, scheduler: str | Path, log: str | Path) -> bool:
    """True when `can_run` accepts the Python and the scheduler, and launchd can open the err log.

    `runnable` is false for a path that is not absolute, for a Python or a program that is not a regular file, for a
    Python with no execute bit, for a program with no read bit, and for a path that the user cannot reach.
    `runnable` is false for a Python path, a program path or an err log path that ends with `/` or `/.`.
    The err log of the job must be absolute, and it is a regular file that the user can write, or no file has its name
    and its folder is a folder that the user can write and search.
    """
    return can_run(python, scheduler) and _can_open_err_log(log)


def _read_job_file(path: Path) -> dict[str, Any] | None:
    """The fields of the job file that `status` shows, or None when the file is not a refresh job of this script.

    Each value that a row holds must have the type that the row needs. The open never waits, so a FIFO with that name
    gives None at once. A missing file raises FileNotFoundError to the caller. Any other error class of FILE_ERRORS gives None.
    """
    try:
        data = read_job_bytes(path, MAX_JOB_BYTES)
        if data is None:
            return None
        plist = plistlib.loads(data)
        program, err_log, when = plist["ProgramArguments"], plist["StandardErrorPath"], plist["StartCalendarInterval"]
        if not isinstance(program, list) or len(program) != PROGRAM_ITEMS:
            return None
        if not all(isinstance(text, str) for text in (program[2], program[4], err_log)):
            return None
        if not isinstance(when, list) or len(when) != len(RUN_HOURS) or not all(_run_fits(item) for item in when):
            return None
        runs = [f"{item['Hour']:02d}:{item['Minute']:02d}" for item in when]
        return {
            "runs": runs,
            "runnable": _is_runnable(program[2], program[4], err_log),
            "err_log": err_log,
        }
    except FileNotFoundError:
        raise
    except FILE_ERRORS:
        return None


def cmd_status(env: sched.Env, args: argparse.Namespace, out: sched.Output) -> int:
    """Print one row for the refresh job. With no job file the row holds the error `not installed`.

    Exit 1 for no job file, a bad job file, a job that launchd does not hold and a job that cannot run. Only a loaded
    and runnable job gives exit 0.

    `runnable` is false for a path that is not absolute, for a Python or a program that is not a regular file, for a
    Python with no execute bit, for a program with no read bit, and for a path that the user cannot reach.
    `runnable` is false for a Python path, a program path or an err log path that ends with `/` or `/.`.
    The err log of the job must be absolute, and it is a regular file that the user can write, or no file has its name
    and its folder is a folder that the user can write and search.
    """
    try:
        fields = _read_job_file(env.host.plist_path(REFRESH_LABEL))
    except FileNotFoundError:
        out.row({"label": REFRESH_LABEL, "error": NOT_INSTALLED})
        return sched.EXIT_LAUNCHD
    if fields is None:
        out.row({"label": REFRESH_LABEL, "error": UNREADABLE})
        return sched.EXIT_LAUNCHD
    try:
        loaded = sched.launchd_state(env, REFRESH_LABEL) != "absent"
    except sched.LaunchdError as exc:
        out.row({"label": REFRESH_LABEL, "error": str(exc)})
        return sched.EXIT_LAUNCHD
    out.row(
        {
            "label": REFRESH_LABEL,
            "loaded": loaded,
            "runs_local": fields["runs"],
            "runnable": fields["runnable"],
            "err_log": fields["err_log"],
        }
    )
    return sched.EXIT_DONE if fields["runnable"] and loaded else sched.EXIT_LAUNCHD


COMMANDS: dict[str, Callable[[sched.Env, argparse.Namespace, sched.Output], int]] = {
    "install": cmd_install,
    "selftest": cmd_selftest,
    "status": cmd_status,
    "uninstall": cmd_uninstall,
}


class _Parser(argparse.ArgumentParser):
    """A parser whose error line starts with the program name, also for the parser of a command."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(sched.EXIT_USAGE, f"{PROGRAM}.py: error: {message}\n")


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    """Parse the command line. A bad argument exits with code 2 inside argparse."""
    parser = _Parser(
        prog=f"{PROGRAM}.py",
        description="Install the launchd job that runs schedule_feed_recorder.py install every 3 hours.",
        epilog=f"exit codes: {EXIT_CODES_TEXT}",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    install = commands.add_parser("install", help="install the refresh job and run it at once")
    install.add_argument("--dry-run", action="store_true", help="show the job, change nothing")
    selftest = commands.add_parser("selftest", help="prove that a launchd job can load a recorder job")
    selftest.add_argument(
        "--in-minutes",
        type=sched.whole_number(1, sched.MAX_SELFTEST_MINUTES),
        default=sched.DEFAULT_SELFTEST_MINUTES,
        metavar="N",
    )
    selftest.add_argument("--dry-run", action="store_true", help="show the job, change nothing")
    commands.add_parser("status", help="show the refresh job")
    uninstall = commands.add_parser("uninstall", help="remove the refresh job and the selftest job")
    uninstall.add_argument("--dry-run", action="store_true", help="show the jobs, change nothing")
    return parser.parse_args(argv)


def _run_command(args: argparse.Namespace, env: sched.Env | None, out: sched.Output) -> int:
    """Run the command and map a failure to its exit code."""
    try:
        return COMMANDS[args.command](env or sched.real_env(), args, out)
    except sched.ScheduleError as exc:
        _say(str(exc))
        return exc.exit_code
    except Exception:  # Last resort: Python would exit 1, and 1 means a refused job here.
        sched.write_stderr(traceback.format_exc())
        return sched.EXIT_INTERNAL


def main(argv: Sequence[str] | None = None, env: sched.Env | None = None) -> int:
    """Run one command. A ScheduleError gives the exit code of its class, and a crash gives 70 with its traceback.

    KeyboardInterrupt and SystemExit are not Exceptions, so they pass through with no exit code of the table.
    A command that finished while its output was closed gives EXIT_OUTPUT, unless it gave a code that is not 0.
    """
    with sched.hide_closed_stdout():
        args = parse_args(sys.argv[1:] if argv is None else argv)
    if env is None and sys.platform != "darwin":
        _say("launchd is a macOS service, this system is not macOS")
        return sched.EXIT_USAGE
    out = sched.Output()
    code = _run_command(args, env, out)
    if not out.failed:
        return code
    _say("the output closed before all rows printed")
    sched.point_at_null_device(sys.stdout)
    return sched.EXIT_OUTPUT if code == sched.EXIT_DONE else code


if __name__ == "__main__":
    sys.exit(main())
