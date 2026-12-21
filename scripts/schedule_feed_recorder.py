#!/usr/bin/env python3
"""Install one launchd job for each F1 session in the next days. Each job starts scripts/record_feed.py.

    uv run python scripts/schedule_feed_recorder.py install            # each session in the next 7 days
    uv run python scripts/schedule_feed_recorder.py install --dry-run  # show the jobs, change nothing
    uv run python scripts/schedule_feed_recorder.py selftest           # prove the launchd chain in about 2 minutes
    uv run python scripts/schedule_feed_recorder.py status
    uv run python scripts/schedule_feed_recorder.py uninstall

A job is a launchd user agent: one property list in ~/Library/LaunchAgents named
dev.pitwall.feed-recorder.<season>-<round>-<session>. launchd starts the job 20 minutes before the session, so a run
needs no terminal and no person, only a Mac that is on and awake. The job holds the Mac awake with caffeinate, records
until the end of the product window and removes its own job. A Mac that is off at the start time runs the job one year
later. The recorder then sees a past end time, exits and removes the job. `status` marks such a job as expired.

The session times come from Jolpica (JolpicaClient.get_races). The kinds and the window end come from SESSION_KINDS.
launchd reads the start time as local wall-clock time. After a time-zone change, run `install` again.

Each command prints one JSON line for each job on stdout. The recorder output of a job goes to
data/live-validation/feed/<date>-<session>, and its logs go to data/live-validation/feed/logs. Exit codes:

    0 done, 1 launchd refused a job or a job could not be stored or the run reached its time limit or `status` found a bad job, 2 usage or too many jobs, 3 nothing to do, 4 the schedule could not be read or took too long, 70 internal error, 74 the output closed before all rows printed

Only the owner runs this script on a Mac. A test never runs launchctl or caffeinate.
"""

import argparse
import asyncio
import os
import plistlib
import re
import stat
import subprocess
import sys
import time
import traceback
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from types import MappingProxyType
from typing import Any, NoReturn
from xml.parsers.expat import ExpatError

import httpx

from pitwall import jobfile, jobloop
from pitwall.api.jolpica import JolpicaClient
from pitwall.errors import JolpicaError, JolpicaHttpError
from pitwall.feedsource.sessions import LEAD_S, SESSION_KINDS
from pitwall.jobfile import MAX_JOB_BYTES, PLIST_MODE, can_run, read_job_bytes, replace_file, time_fields_fit
from pitwall.jobio import (
    Output,
    hide_closed_stdout,
    open_without_waiting,
    point_at_null_device,
    whole_number,
    write_stderr,
)
from pitwall.models import Race

PROGRAM = "schedule_feed_recorder"
EXIT_DONE = 0
EXIT_LAUNCHD = 1
EXIT_USAGE = 2
EXIT_NOTHING = 3
EXIT_SCHEDULE = 4
EXIT_INTERNAL = 70
EXIT_OUTPUT = 74
EXIT_CODES_TEXT = (
    "0 done, 1 launchd refused a job or a job could not be stored or the run reached its time limit or `status` found a bad job, "
    "2 usage or too many jobs, 3 nothing to do, 4 the schedule could not be read or took too long, 70 internal error, "
    "74 the output closed before all rows printed"
)
CAFFEINATE = "/usr/bin/caffeinate"
LAUNCHCTL = "/bin/launchctl"
# `launchctl print` exits with 113 when launchd holds no such service (measured on macOS 27.0.1).
LAUNCHD_NO_SERVICE = 113
LABEL_PREFIX = "dev.pitwall.feed-recorder"
SELFTEST_LABEL = f"{LABEL_PREFIX}.selftest"
DEFAULT_DAYS = 7
MAX_DAYS = 30
MAX_JOBS = 30
# Bound: `status` and `uninstall` visit at most this many installed jobs.
MAX_LISTED_JOBS = 200
PROGRAM_ITEMS = 9
DEFAULT_SELFTEST_MINUTES = 2
MAX_SELFTEST_MINUTES = 60
SELFTEST_RECORD_S = 60
# Bound: one launchctl call waits at most this long.
LAUNCHCTL_TIMEOUT_S = 30.0
# Bound: one `install` run ends within this long of its start. No launchctl call starts with less than
# LAUNCHCTL_TIMEOUT_S left, so the last call ends before the deadline (at most 600.25 s with one unload pause).
# A blocked name lookup leaves one daemon thread behind and does not hold the run (see pitwall.jobloop).
RUN_LIMIT_S = 600.0
# Bound: one season read stops after this long, also when a name lookup blocks. A run reads 2 seasons: 240 s at most.
FETCH_LIMIT_S = 120.0
# Bound: after a bootout the wait is UNLOAD_ATTEMPTS state checks, UNLOAD_PAUSE_S apart (5 s in all).
UNLOAD_ATTEMPTS = 20
UNLOAD_PAUSE_S = 0.25
UTC_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
# The longest label that record_feed.check_label takes, so a job that this script names can remove itself.
MAX_LABEL_CHARS = 128
# A label becomes a file name and a launchctl target, so nothing outside this shape is accepted. The digits are ASCII only.
LABEL_PATTERN = re.compile(r"dev\.pitwall\.feed-recorder\.(?:[0-9]{4}-[0-9]{1,2}-[a-z0-9]+(?:-[a-z0-9]+)*|selftest)")
EARLIEST_SEASON = 1950
LATEST_SEASON = 9999
MAX_ROUND = 99
# A job fires 20 minutes before the start: 5 minutes before the product window opens at start - LEAD_S.
FIRE_EARLY_S = 300
FIRE_LEAD_S = LEAD_S + FIRE_EARLY_S
# launchd needs this long to load a job, so a session that is live now fires at least this far ahead.
MIN_LEAD_S = 60
END_FORMAT = "%Y-%m-%dT%H:%M:%S"


class ScheduleError(Exception):
    """A failure that the command line reports on stderr with its own exit code."""

    exit_code = EXIT_LAUNCHD


class UsageError(ScheduleError):
    """The command cannot run here: the system is not macOS or the home folder is unknown."""

    exit_code = EXIT_USAGE


class ScheduleReadError(ScheduleError):
    """The schedule could not be read, or it holds two sessions with one label."""

    exit_code = EXIT_SCHEDULE


@dataclass(frozen=True)
class Host:
    """Where the jobs live on one Mac."""

    repo: Path
    agents_dir: Path
    uid: int

    @property
    def python(self) -> Path:
        return self.repo / ".venv" / "bin" / "python"

    @property
    def recorder(self) -> Path:
        return self.repo / "scripts" / "record_feed.py"

    @property
    def feed_dir(self) -> Path:
        return self.repo / "data" / "live-validation" / "feed"

    @property
    def log_dir(self) -> Path:
        return self.feed_dir / "logs"

    @property
    def domain(self) -> str:
        return f"gui/{self.uid}"

    def plist_path(self, label: str) -> Path:
        return self.agents_dir / f"{label}.plist"


@dataclass(frozen=True)
class Job:
    """One recorder run that launchd starts. `folder` is the name of the output folder below the feed folder."""

    label: str
    session: str
    season: int | None
    round: int | None
    fire_at: datetime
    end_at: datetime
    folder: str

    @property
    def end_text(self) -> str:
        return self.end_at.strftime(END_FORMAT)


def _say(text: str) -> None:
    """Write one line to stderr, in the form of each message of this script."""
    write_stderr(f"{PROGRAM}: {text}\n")


def is_job_label(text: str) -> bool:
    """True for a feed recorder job label: the shape of LABEL_PATTERN and at most MAX_LABEL_CHARS characters."""
    return len(text) <= MAX_LABEL_CHARS and LABEL_PATTERN.fullmatch(text) is not None


def slug(label: str) -> str:
    """The label of a session kind in lower case, with a dash for each space."""
    return label.lower().replace(" ", "-")


def _numbers_fit(race: Race) -> bool:
    return EARLIEST_SEASON <= race.season <= LATEST_SEASON and 1 <= race.round <= MAX_ROUND


def _race_jobs(race: Race, soonest: datetime, horizon: datetime) -> list[Job]:
    """The jobs of one race. A kind with no start gives none. Bound: one pass over the kinds of SESSION_KINDS."""
    jobs = []
    for kind in SESSION_KINDS:
        start = getattr(race, kind.field)
        if start is None:
            continue
        start = start.astimezone(UTC)
        # The window test comes first: a start in the year 9999 must not reach the addition, which would overflow.
        if start > horizon:
            continue
        end = start + timedelta(seconds=kind.run_s + kind.trail_s)
        # A job that could only fire at or after its end would record nothing, so it is not planned.
        if soonest >= end:
            continue
        name = slug(kind.label)
        fire = max(jobfile.floor_minute(start - timedelta(seconds=FIRE_LEAD_S)), soonest)
        label = f"{LABEL_PREFIX}.{race.season}-{race.round}-{name}"
        jobs.append(Job(label, kind.label, race.season, race.round, fire, end, f"{start:%Y-%m-%d}-{name}"))
    return jobs


def plan_jobs(races: Sequence[Race], now: datetime, days: int) -> list[Job]:
    """One job for each session that starts in the window or is live now, in order of fire time, then label.

    Bound: one pass over the races, at most 5,235 for each of 2 answers. A race with a number that no label can hold is
    skipped, and one stderr line gives their count. Raise ScheduleReadError when two sessions give one label.
    """
    now = now.astimezone(UTC)
    horizon = now + timedelta(days=days)
    soonest = jobfile.ceil_minute(now + timedelta(seconds=MIN_LEAD_S))
    planned: dict[str, Job] = {}
    fit = [race for race in races if _numbers_fit(race)]
    if len(fit) < len(races):
        _say(f"races skipped because the season or the round is out of range: {len(races) - len(fit)}")
    for race in fit:
        for job in _race_jobs(race, soonest, horizon):
            if job.label in planned:
                raise ScheduleReadError(f"the schedule gives the job {job.label} twice")  # noqa: TRY003 - names the job
            planned[job.label] = job
    return sorted(planned.values(), key=lambda job: (job.fire_at, job.label))


def build_plist(job: Job, host: Host, tz: tzinfo | None = None) -> dict[str, Any]:
    """The property list of one job. The program is the recorder, which removes the job at its end."""
    out_dir = host.feed_dir / job.folder
    return {
        "Label": job.label,
        "ProgramArguments": [
            CAFFEINATE,
            "-is",
            str(host.python),
            "-I",
            str(host.recorder),
            str(out_dir),
            job.end_text,
            "--remove-job",
            job.label,
        ],
        "StartCalendarInterval": jobfile.calendar_interval(job.fire_at, tz),
        "WorkingDirectory": str(host.repo),
        "StandardOutPath": str(host.log_dir / f"{job.label}.out.log"),
        "StandardErrorPath": str(host.log_dir / f"{job.label}.err.log"),
        "KeepAlive": False,
        "LaunchOnlyOnce": True,
    }


class LaunchdError(ScheduleError):
    """launchctl could not run, or launchd refused what it asked."""


class LaunchTimeoutError(LaunchdError):
    """A launchctl call ran past LAUNCHCTL_TIMEOUT_S, so launchd may or may not have done what the call asked."""


class StillHeldError(LaunchdError):
    """launchd still holds the job after the bootout, so the job is not lost and `install_job` adds no words."""


class RunLimitError(LaunchdError):
    """The run reached RUN_LIMIT_S, so no later launchctl call starts. The exit code is 1, as for a refused job.

    `words` ends the line of `_install_all`. `install_job` sets it from the last launchctl event, and it can be empty.
    """

    words = ""


class PlistError(ScheduleError):
    """A job has a value that a property list cannot store, or its file cannot be written."""


@dataclass(frozen=True)
class Env:
    """Each outside thing the scheduler touches, so a test can replace it."""

    host: Host
    clock: Callable[[], datetime]
    # Seconds of a clock that never steps back and counts a sleep. Only the deadline of an `install` run reads it.
    run_clock: Callable[[], float]
    launchctl: Callable[[Sequence[str]], subprocess.CompletedProcess[str]]
    fetch: Callable[[int], list[Race]]
    sleep: Callable[[float], None]
    tz: tzinfo | None


def run_launchctl(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run one launchctl command and give back its exit code and output. A failure to run it is a LaunchdError."""
    command = [LAUNCHCTL, *args]
    try:
        return subprocess.run(  # noqa: S603 - fixed program, no shell, fixed verbs, the numeric uid and checked labels
            command, capture_output=True, text=True, timeout=LAUNCHCTL_TIMEOUT_S, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise LaunchTimeoutError(f"cannot run launchctl: {exc}") from exc  # noqa: TRY003 - names the failed step
    except OSError as exc:
        raise LaunchdError(f"cannot run launchctl: {exc}") from exc  # noqa: TRY003 - names the failed step


async def _get_races(
    year: int, transport: httpx.AsyncBaseTransport | None, sleep: Callable[[float], Any] | None, limit_s: float
) -> list[Race]:
    async with asyncio.timeout(limit_s), JolpicaClient(transport=transport, sleep=sleep, trust_env=False) as client:
        return await client.get_races(year)


def fetch_races(
    year: int,
    transport: httpx.AsyncBaseTransport | None = None,
    sleep: Callable[[float], Any] | None = None,
    limit_s: float = FETCH_LIMIT_S,
) -> list[Race]:
    """Read the races of one season from Jolpica. A Jolpica failure is a ScheduleReadError that names the year.

    The text holds the year and the error class, and for a bad status the code. It never holds the text of the error,
    because that text can hold a part of the answer. Bound: one client call, at most 4 requests of 10 s each, and the whole
    read stops after `limit_s` seconds. A blocked name lookup leaves one daemon thread behind and does not hold the read.
    Only a test sets `limit_s`, so that it needs no real wait of 120 s.
    """
    try:
        return jobloop.run(_get_races(year, transport, sleep, limit_s))
    except JolpicaHttpError as exc:
        raise ScheduleReadError(f"cannot read the schedule of {year}: HTTP {exc.status}") from exc  # noqa: TRY003 - names the year
    except JolpicaError as exc:
        raise ScheduleReadError(f"cannot read the schedule of {year}: {type(exc).__name__}") from exc  # noqa: TRY003 - names the year
    except TimeoutError as exc:
        raise ScheduleReadError(f"cannot read the schedule of {year}: no answer in {limit_s:g} s") from exc  # noqa: TRY003 - names the year


def launchd_state(env: Env, label: str) -> str:
    """One of absent, idle or running, as launchd reports the job now.

    Only the no-such-service code means absent. Any other failure raises, so a job that launchd holds never reads as absent.
    """
    done = env.launchctl(["print", f"{env.host.domain}/{label}"])
    if done.returncode == LAUNCHD_NO_SERVICE:
        return "absent"
    if done.returncode != 0:
        raise LaunchdError(f"cannot read the state of {label} from launchd ({done.returncode}): {done.stderr.strip()}")  # noqa: TRY003 - names the job
    running = any(line.strip() == "state = running" for line in done.stdout.splitlines())
    return "running" if running else "idle"


def _checked(env: Env, args: Sequence[str]) -> None:
    done = env.launchctl(args)
    if done.returncode != 0:
        raise LaunchdError(f"launchctl {' '.join(args)} failed ({done.returncode}): {done.stderr.strip()}")  # noqa: TRY003 - names the command


def _unload(env: Env, label: str, state: str) -> None:
    """Take a loaded job out of launchd and wait until launchd lets go of it."""
    if state == "absent":
        return
    _checked(env, ["bootout", f"{env.host.domain}/{label}"])
    # launchd answers a bootout before the job is gone, and a bootstrap in that gap fails.
    # Bound: UNLOAD_ATTEMPTS state checks and as many sleeps of UNLOAD_PAUSE_S (5 s in all).
    for _ in range(UNLOAD_ATTEMPTS):
        if launchd_state(env, label) == "absent":
            return
        env.sleep(UNLOAD_PAUSE_S)
    raise StillHeldError(f"launchd still holds {label} after the bootout")  # noqa: TRY003 - names the job


def render_plist(env: Env, job: Job) -> bytes:
    """The bytes of the property list of one job, or a PlistError that names the job."""
    try:
        return plistlib.dumps(build_plist(job, env.host, env.tz))
    except (TypeError, ValueError, OverflowError) as exc:
        raise PlistError(f"{job.label} cannot be stored in a property list: {exc}") from exc  # noqa: TRY003 - names the job


def _store_job(env: Env, label: str, payload: bytes, state: str) -> Path:
    """Make the folders, unload the old job and write the new file. A failed write is a PlistError."""
    host = env.host
    path = host.plist_path(label)
    try:
        host.log_dir.mkdir(parents=True, exist_ok=True)
        host.agents_dir.mkdir(parents=True, exist_ok=True)
        _unload(env, label, state)
        replace_file(path, payload, label)
    except OSError as exc:
        raise PlistError(f"{label} cannot be stored: {exc}") from exc  # noqa: TRY003 - names the job
    return path


def _holds(path: Path, payload: bytes) -> bool:
    """True when a plain file with mode 0644 holds exactly the payload. A link, a FIFO or a read error gives False."""
    try:
        with open(path, "rb", opener=lambda name, flags: open_without_waiting(name, flags | os.O_NOFOLLOW)) as handle:
            mode = os.fstat(handle.fileno()).st_mode
            return handle.read(len(payload) + 1) == payload and mode == stat.S_IFREG | PLIST_MODE
    except OSError:
        return False


# The words that end an error line, for the last launchctl event of one `install_job` call. No event gives no words.
# The table is read-only: a plain `dict` would let any code change a word of an error line at run time.
EVENT_WORDS = MappingProxyType(
    {
        "accepted": ", launchd accepted the bootout of {label}",
        "released": ", launchd no longer holds {label}",
        "unknown": ", the state of {label} in launchd is not known",
    }
)


@dataclass
class _BootoutWatch:
    """A launchctl that keeps the last event that shows the state of the job in launchd. One object lives for one call.

    The events: a bootout that returned 0 (accepted), then a print that returned LAUNCHD_NO_SERVICE (released), and a
    bootout or a bootstrap that timed out (unknown). A print that times out changes nothing in launchd, so it is no event.
    """

    launchctl: Callable[[Sequence[str]], subprocess.CompletedProcess[str]]
    event: str = ""

    def __call__(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        try:
            done = self.launchctl(args)
        except LaunchTimeoutError:
            if args[0] != "print":
                self.event = "unknown"
            raise
        if args[0] == "bootout" and done.returncode == 0:
            self.event = "accepted"
        elif args[0] == "print" and self.event == "accepted" and done.returncode == LAUNCHD_NO_SERVICE:
            self.event = "released"
        return done

    def words(self, label: str) -> str:
        return EVENT_WORDS.get(self.event, "").format(label=label)


def install_job(env: Env, label: str, payload: bytes) -> str:
    """Write the property list of the job and load it. The answer is installed, kept-running or unchanged.

    A running job stays, and so does an idle one with the same bytes. A refused load, or any exception, leaves no file.
    An error ends with the words of the last launchctl event (EVENT_WORDS), one time. A StillHeldError has none.
    """
    state = launchd_state(env, label)
    if state == "running":
        return "kept-running"
    # `os.path.isdir` gives False for a folder that the user cannot reach, and `_store_job` then names that folder in a
    # PlistError. `Path.is_dir` of Python 3.13 raises PermissionError there, and the run would end as a crash.
    if state == "idle" and os.path.isdir(env.host.log_dir) and _holds(env.host.plist_path(label), payload):
        return "unchanged"
    watch = _BootoutWatch(env.launchctl)
    watched = replace(env, launchctl=watch)
    try:
        path = _store_job(watched, label, payload, state)
        try:
            _checked(watched, ["bootstrap", env.host.domain, str(path)])
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    except (LaunchdError, PlistError) as exc:
        words = watch.words(label)
        if isinstance(exc, RunLimitError):
            exc.words = words
        elif words and not isinstance(exc, StillHeldError):
            raise type(exc)(f"{exc}{words}") from exc
        raise
    return "installed"


def _job_row(env: Env, job: Job, action: str) -> dict[str, Any]:
    """The JSON row of one job. A session job names its season, round and session. The self test names none."""
    row: dict[str, Any] = {"action": action, "label": job.label}
    if job.season is not None:
        row.update(season=job.season, round=job.round, session=job.session)
    row.update(
        fires_local=job.fire_at.astimezone(env.tz).isoformat(timespec="minutes"),
        fires_utc=job.fire_at.strftime(UTC_FORMAT),
        ends_utc=job.end_at.strftime(UTC_FORMAT),
        out_dir=str(env.host.feed_dir / job.folder),
    )
    return row


def _before(env: Env, deadline: float) -> Env:
    """The env with a launchctl that refuses a call when less than LAUNCHCTL_TIMEOUT_S remain before the deadline.

    A call that starts keeps its own limit of LAUNCHCTL_TIMEOUT_S and still ends before the deadline. The refusal is a
    RunLimitError. `Env.launchctl` takes the arguments only, so the wrapper has the same type and adds no seam.
    """
    latest = deadline - LAUNCHCTL_TIMEOUT_S

    def launchctl(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        if env.run_clock() > latest:
            raise RunLimitError(f"the run reached its limit of {RUN_LIMIT_S:.0f} s before launchctl {args[0]}")  # noqa: TRY003 - names the step
        return env.launchctl(args)

    return replace(env, launchctl=launchctl)


def _install_all(env: Env, jobs: Sequence[Job], dry_run: bool, out: Output) -> int:
    """Install the jobs in order and print one row for each. One bad property list installs nothing.

    A RunLimitError names the jobs that it did not install. Bound: one pass over the jobs, at most MAX_JOBS.
    """
    payloads = [render_plist(env, job) for job in jobs]
    # Not `Path.exists`: in Python 3.13 it raises PermissionError for a path that the user cannot reach.
    if not dry_run and not os.path.exists(env.host.python):
        _say(f"no project Python at {env.host.python}, run `uv sync` in the checkout")
        return EXIT_USAGE
    for index, (job, payload) in enumerate(zip(jobs, payloads, strict=True)):
        try:
            action = "would-install" if dry_run else install_job(env, job.label, payload)
        except RunLimitError as exc:
            names = ", ".join(left.label for left in jobs[index:])
            raise RunLimitError(f"{exc}, jobs not installed: {names}{exc.words}") from exc  # noqa: TRY003 - names the jobs
        out.row(_job_row(env, job, action))
    return EXIT_DONE


def _too_many(env: Env, jobs: Sequence[Job]) -> str | None:
    """The refusal line when the run would leave more than MAX_LISTED_JOBS recorder jobs, or None.

    The count joins the installed labels with the planned labels, so a planned job that is installed counts once.
    `uninstall` lists MAX_LISTED_JOBS jobs at most, so a bigger folder could not be cleared in one run.
    Bound: one folder read and one set of at most MAX_LISTED_JOBS + MAX_JOBS labels.
    """
    labels, truncated = installed_labels(env.host)
    total = len({*labels, *(job.label for job in jobs)})
    if not truncated and total <= MAX_LISTED_JOBS:
        return None
    count = f"more than {MAX_LISTED_JOBS}" if truncated else str(total)
    repair = f"run `uv run python scripts/{PROGRAM}.py uninstall` and then `install` again"
    return f"{count} jobs would be installed, the limit is {MAX_LISTED_JOBS}, {repair}"


def cmd_install(env: Env, args: argparse.Namespace, out: Output) -> int:
    """Install one job for each session that starts in the next days or is live now."""
    now = env.clock()
    deadline = env.run_clock() + RUN_LIMIT_S
    # Bound: at most two years, so at most two seasons are read.
    years = sorted({now.year, (now + timedelta(days=args.days)).year})
    races = [race for year in years for race in env.fetch(year)]
    jobs = plan_jobs(races, now, args.days)
    if not jobs:
        _say(f"no session starts in the next {args.days} days")
        return EXIT_NOTHING
    if len(jobs) > MAX_JOBS:
        _say(
            f"{len(jobs)} sessions start in the next {args.days} days, the limit is {MAX_JOBS} jobs, so use a smaller --days"
        )
        return EXIT_USAGE
    refusal = _too_many(env, jobs)
    if refusal is not None:
        _say(refusal)
        return EXIT_USAGE
    return _install_all(_before(env, deadline), jobs, args.dry_run, out)


def cmd_selftest(env: Env, args: argparse.Namespace, out: Output) -> int:
    """Install one job that fires in a few minutes, records for SELFTEST_RECORD_S and removes itself."""
    fire = jobfile.ceil_minute(env.clock().astimezone(UTC) + timedelta(minutes=args.in_minutes))
    end = fire + timedelta(seconds=SELFTEST_RECORD_S)
    job = Job(SELFTEST_LABEL, "selftest", None, None, fire, end, f"selftest-{fire:%Y%m%dT%H%MZ}")
    return _install_all(env, [job], args.dry_run, out)


def installed_labels(host: Host) -> tuple[list[str], bool]:
    """The feed recorder jobs that have a property list, and no other launch agent.

    Bound: at most MAX_LISTED_JOBS labels, in order. The flag says that the folder holds more.
    """
    names = sorted(path.stem for path in host.agents_dir.glob(f"{LABEL_PREFIX}.*.plist"))
    labels = [name for name in names if is_job_label(name)]
    return labels[:MAX_LISTED_JOBS], len(labels) > MAX_LISTED_JOBS


def _read_job_file(path: Path) -> dict[str, Any] | None:
    """The fields of a job file that `status` shows, or None when the file is not a job of this script.

    The file is outside input, so each value that a row holds must have the type that the row needs.
    A binary property list of deeply nested arrays makes `plistlib` raise RecursionError, so that error is caught too.
    The read never waits and takes MAX_JOB_BYTES at most, so a FIFO or a longer file gives an error row.
    The field `runnable` is the answer of `can_run`.
    `runnable` is false for a path that is not absolute, for a Python or a program that is not a regular file, for a
    Python with no execute bit, for a program with no read bit, and for a path that the user cannot reach.
    `runnable` is false for a Python path or a program path that ends with `/` or `/.`.
    """
    try:
        data = read_job_bytes(path, MAX_JOB_BYTES)
        if data is None:
            return None
        plist = plistlib.loads(data)
        program = plist["ProgramArguments"]
        when = plist["StartCalendarInterval"]
        if not isinstance(program, list) or len(program) != PROGRAM_ITEMS:
            return None
        texts = (program[2], program[4], program[5], program[6])
        if not all(isinstance(item, str) for item in texts):
            return None
        if not time_fields_fit(when):
            return None
        return {
            "fires_local": f"{when['Month']:02d}-{when['Day']:02d} {when['Hour']:02d}:{when['Minute']:02d}",
            "end": datetime.strptime(program[6], END_FORMAT).replace(tzinfo=UTC),
            "out_dir": program[5],
            "runnable": can_run(program[2], program[4]),
        }
    except (OSError, ValueError, ExpatError, KeyError, TypeError, RecursionError):
        return None


def _status_row(env: Env, label: str) -> dict[str, Any]:
    """The status of one job, or an error row when its file or its launchd state cannot be read."""
    fields = _read_job_file(env.host.plist_path(label))
    if fields is None:
        return {"label": label, "error": "unreadable property list"}
    try:
        loaded = launchd_state(env, label) != "absent"
    except LaunchdError as exc:
        return {"label": label, "error": str(exc)}
    return {
        "label": label,
        "loaded": loaded,
        "fires_local": fields["fires_local"],
        "ends_utc": fields["end"].strftime(UTC_FORMAT),
        "out_dir": fields["out_dir"],
        "runnable": fields["runnable"],
        "expired": fields["end"] <= env.clock(),
    }


def _list_labels(env: Env) -> tuple[list[str], bool]:
    """The installed labels. A folder with more than MAX_LISTED_JOBS jobs gives one stderr line and the flag."""
    labels, truncated = installed_labels(env.host)
    if truncated:
        _say(f"more than {MAX_LISTED_JOBS} jobs are installed, the list holds the first {MAX_LISTED_JOBS}")
    return labels, truncated


def cmd_status(env: Env, args: argparse.Namespace, out: Output) -> int:
    """Print one row for each installed job. A bad job or a list that was cut gives exit 1."""
    labels, truncated = _list_labels(env)
    broken = truncated
    for label in labels:
        row = _status_row(env, label)
        broken = broken or "error" in row
        out.row(row)
    return EXIT_LAUNCHD if broken else EXIT_DONE


def uninstall_job(env: Env, label: str) -> str:
    """Take the job out of launchd, then delete its file. The answer is removed or absent.

    The order matters for a failed unload: the file stays, so the next uninstall still lists the job.
    """
    state = launchd_state(env, label)
    _unload(env, label, state)
    path = env.host.plist_path(label)
    had_file = path.exists()
    path.unlink(missing_ok=True)
    return "removed" if had_file or state != "absent" else "absent"


def cmd_uninstall(env: Env, args: argparse.Namespace, out: Output) -> int:
    """Remove the named jobs, or each installed job. A failed job does not stop the others."""
    labels, truncated = (args.labels, False) if args.labels else _list_labels(env)
    failed = truncated
    for label in labels:
        try:
            action = "would-remove" if args.dry_run else uninstall_job(env, label)
        except (LaunchdError, OSError) as exc:
            _say(f"{label}: {exc}")
            failed = True
            continue
        out.row({"action": action, "label": label})
    return EXIT_LAUNCHD if failed else EXIT_DONE


COMMANDS: dict[str, Callable[[Env, argparse.Namespace, Output], int]] = {
    "install": cmd_install,
    "selftest": cmd_selftest,
    "status": cmd_status,
    "uninstall": cmd_uninstall,
}


class _Parser(argparse.ArgumentParser):
    """A parser whose error line starts with the program name, also for the parser of a command."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(EXIT_USAGE, f"{PROGRAM}.py: error: {message}\n")


def _label_argument(text: str) -> str:
    """The argparse check of a job label: a bad label ends the command line with exit 2."""
    if not is_job_label(text):
        raise argparse.ArgumentTypeError("not a feed recorder job label")  # noqa: TRY003 - argparse prints it
    return text


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    """Parse the command line. A bad argument exits with code 2 inside argparse."""
    parser = _Parser(
        prog=f"{PROGRAM}.py",
        description="Schedule scripts/record_feed.py with launchd, one job for each session.",
        epilog=f"exit codes: {EXIT_CODES_TEXT}",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    install = commands.add_parser("install", help="install one job for each session in the next days")
    install.add_argument("--days", type=whole_number(1, MAX_DAYS), default=DEFAULT_DAYS, metavar="N")
    install.add_argument("--dry-run", action="store_true", help="show the jobs, change nothing")
    selftest = commands.add_parser("selftest", help="install one job that fires in a few minutes")
    selftest.add_argument(
        "--in-minutes", type=whole_number(1, MAX_SELFTEST_MINUTES), default=DEFAULT_SELFTEST_MINUTES, metavar="N"
    )
    selftest.add_argument("--dry-run", action="store_true", help="show the job, change nothing")
    commands.add_parser("status", help="list the installed jobs")
    uninstall = commands.add_parser("uninstall", help="remove the installed jobs")
    uninstall.add_argument("labels", nargs="*", type=_label_argument, metavar="LABEL", help="default: each job")
    uninstall.add_argument("--dry-run", action="store_true", help="show the jobs, change nothing")
    return parser.parse_args(argv)


def real_env() -> Env:
    """The real Mac: launchctl, the Jolpica API, this checkout and the launch agents of the user."""
    try:
        agents_dir = Path.home() / "Library" / "LaunchAgents"
    except RuntimeError as exc:
        raise UsageError("the home folder is unknown") from exc  # noqa: TRY003 - names the cause
    host = Host(repo=Path(__file__).resolve().parent.parent, agents_dir=agents_dir, uid=os.getuid())
    return Env(
        host=host,
        clock=lambda: datetime.now(UTC),
        run_clock=lambda: time.clock_gettime(time.CLOCK_MONOTONIC),
        launchctl=run_launchctl,
        fetch=fetch_races,
        sleep=time.sleep,
        tz=None,
    )


def _run_command(args: argparse.Namespace, env: Env | None, out: Output) -> int:
    """Run the command and map a failure to its exit code."""
    try:
        return COMMANDS[args.command](env or real_env(), args, out)
    except ScheduleError as exc:
        _say(str(exc))
        return exc.exit_code
    except Exception:  # Last resort: Python would exit 1, and 1 means a refused job here.
        write_stderr(traceback.format_exc())
        return EXIT_INTERNAL


def main(argv: Sequence[str] | None = None, env: Env | None = None) -> int:
    """Run one command. A ScheduleError gives the exit code of its class, and a crash gives 70 with its traceback.

    KeyboardInterrupt and SystemExit are not Exceptions, so they pass through with no exit code of the table.
    A command that finished while its output was closed gives EXIT_OUTPUT, unless it gave a code that is not 0.
    """
    with hide_closed_stdout():
        args = parse_args(sys.argv[1:] if argv is None else argv)
    if env is None and sys.platform != "darwin":
        _say("launchd is a macOS service, this system is not macOS")
        return EXIT_USAGE
    out = Output()
    code = _run_command(args, env, out)
    if not out.failed:
        return code
    _say("the output closed before all rows printed")
    point_at_null_device(sys.stdout)
    return EXIT_OUTPUT if code == EXIT_DONE else code


if __name__ == "__main__":
    sys.exit(main())
