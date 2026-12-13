#!/usr/bin/env python3
"""Install one launchd job for each F1 session in the next days. Each job starts scripts/record_feed.py.

    uv run python scripts/schedule_feed_recorder.py install            # each session in the next 7 days
    uv run python scripts/schedule_feed_recorder.py install --dry-run  # show the jobs, change nothing
    uv run python scripts/schedule_feed_recorder.py selftest           # prove the launchd chain in about 2 minutes

The session times come from Jolpica (JolpicaClient.get_races). The kinds and the window end come from SESSION_KINDS.
"""

import argparse
import asyncio
import json
import os
import plistlib
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

import httpx

from pitwall.api.jolpica import JolpicaClient
from pitwall.errors import JolpicaError, JolpicaHttpError
from pitwall.feedsource.sessions import LEAD_S, SESSION_KINDS
from pitwall.models import Race

PROGRAM = "schedule_feed_recorder"
EXIT_DONE = 0
EXIT_LAUNCHD = 1
EXIT_USAGE = 2
EXIT_NOTHING = 3
EXIT_SCHEDULE = 4
CAFFEINATE = "/usr/bin/caffeinate"
LAUNCHCTL = "/bin/launchctl"
# `launchctl print` exits with 113 when launchd holds no such service (measured on macOS 27.0.1).
LAUNCHD_NO_SERVICE = 113
LABEL_PREFIX = "dev.pitwall.feed-recorder"
SELFTEST_LABEL = f"{LABEL_PREFIX}.selftest"
DEFAULT_DAYS = 7
MAX_DAYS = 30
MAX_JOBS = 30
DEFAULT_SELFTEST_MINUTES = 2
MAX_SELFTEST_MINUTES = 60
SELFTEST_RECORD_S = 60
# Bound: one launchctl call waits at most this long.
LAUNCHCTL_TIMEOUT_S = 30.0
# Bound: after a bootout the wait is UNLOAD_ATTEMPTS state checks, UNLOAD_PAUSE_S apart (5 s in all).
UNLOAD_ATTEMPTS = 20
UNLOAD_PAUSE_S = 0.25
# launchd loaded the job files of the lab installer with this mode (the recordings of 2026-12-05 and 2026-12-06).
PLIST_MODE = 0o644
UTC_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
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
    print(f"{PROGRAM}: {text}", file=sys.stderr)


def floor_minute(moment: datetime) -> datetime:
    return moment.replace(second=0, microsecond=0)


def ceil_minute(moment: datetime) -> datetime:
    floor = floor_minute(moment)
    return floor if floor == moment else floor + timedelta(minutes=1)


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
        end = start + timedelta(seconds=kind.run_s + kind.trail_s)
        # A job that could only fire at or after its end would record nothing, so it is not planned.
        if start > horizon or soonest >= end:
            continue
        name = slug(kind.label)
        fire = max(floor_minute(start - timedelta(seconds=FIRE_LEAD_S)), soonest)
        label = f"{LABEL_PREFIX}.{race.season}-{race.round}-{name}"
        jobs.append(Job(label, kind.label, race.season, race.round, fire, end, f"{start:%Y-%m-%d}-{name}"))
    return jobs


def plan_jobs(races: Sequence[Race], now: datetime, days: int) -> list[Job]:
    """One job for each session that starts in the window or is live now, in order of fire time, then label.

    Bound: one pass over the races, at most 200 for two seasons. A race with a number that no label can hold is skipped
    with one stderr line. Raise ScheduleReadError when two sessions give one label, because they would replace each other.
    """
    now = now.astimezone(UTC)
    horizon = now + timedelta(days=days)
    soonest = ceil_minute(now + timedelta(seconds=MIN_LEAD_S))
    planned: dict[str, Job] = {}
    for race in races:
        if not _numbers_fit(race):
            _say(f"skipping a race with the season {race.season} and the round {race.round}: out of range")
            continue
        for job in _race_jobs(race, soonest, horizon):
            if job.label in planned:
                raise ScheduleReadError(f"the schedule gives the job {job.label} twice")  # noqa: TRY003 - names the job
            planned[job.label] = job
    return sorted(planned.values(), key=lambda job: (job.fire_at, job.label))


def calendar_interval(fire_at: datetime, tz: tzinfo | None = None) -> dict[str, int]:
    """The launchd start time. launchd reads it as local wall-clock time, so the date of the fire time sets the offset."""
    local = fire_at.astimezone(tz)
    return {"Month": local.month, "Day": local.day, "Hour": local.hour, "Minute": local.minute}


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
        "StartCalendarInterval": calendar_interval(job.fire_at, tz),
        "WorkingDirectory": str(host.repo),
        "StandardOutPath": str(host.log_dir / f"{job.label}.out.log"),
        "StandardErrorPath": str(host.log_dir / f"{job.label}.err.log"),
        "KeepAlive": False,
        "LaunchOnlyOnce": True,
    }


class LaunchdError(ScheduleError):
    """launchctl could not run, or launchd refused what it asked."""


class PlistError(ScheduleError):
    """A job has a value that a property list cannot store, or its file cannot be written."""


@dataclass(frozen=True)
class Env:
    """Each outside thing the scheduler touches, so a test can replace it."""

    host: Host
    clock: Callable[[], datetime]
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
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LaunchdError(f"cannot run launchctl: {exc}") from exc  # noqa: TRY003 - names the failed step


async def _get_races(
    year: int, transport: httpx.AsyncBaseTransport | None, sleep: Callable[[float], Any] | None
) -> list[Race]:
    async with JolpicaClient(transport=transport, sleep=sleep) as client:
        return await client.get_races(year)


def fetch_races(
    year: int, transport: httpx.AsyncBaseTransport | None = None, sleep: Callable[[float], Any] | None = None
) -> list[Race]:
    """Read the races of one season from Jolpica. A Jolpica failure is a ScheduleReadError that names the year.

    The text holds the year and the error class, and for a bad status the code. It never holds the text of the error,
    because that text can hold a part of the answer. Bound: one client call, at most 4 requests of 10 s each.
    """
    try:
        return asyncio.run(_get_races(year, transport, sleep))
    except JolpicaHttpError as exc:
        raise ScheduleReadError(f"cannot read the schedule of {year}: HTTP {exc.status}") from exc  # noqa: TRY003 - names the year
    except JolpicaError as exc:
        raise ScheduleReadError(f"cannot read the schedule of {year}: {type(exc).__name__}") from exc  # noqa: TRY003 - names the year


def _launchd_state(env: Env, label: str) -> str:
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
        if _launchd_state(env, label) == "absent":
            return
        env.sleep(UNLOAD_PAUSE_S)
    raise LaunchdError(f"launchd still holds {label} after the bootout")  # noqa: TRY003 - names the job


def render_plist(env: Env, job: Job) -> bytes:
    """The bytes of the property list of one job, or a PlistError that names the job."""
    try:
        return plistlib.dumps(build_plist(job, env.host, env.tz))
    except (TypeError, ValueError, OverflowError) as exc:
        raise PlistError(f"{job.label} cannot be stored in a property list: {exc}") from exc  # noqa: TRY003 - names the job


def _replace_file(path: Path, payload: bytes, label: str) -> None:
    """Put the payload at the path in one step, through a scratch file that never outlives a failure.

    launchd loads *.plist at login, so the half-written file has another suffix. The scratch file starts with mode
    0600, and chmod sets 0644 whatever the umask. Any exception, also a KeyboardInterrupt, removes the scratch file.
    """
    scratch: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=f"{label}.", suffix=".scratch", delete=False
        ) as handle:
            scratch = Path(handle.name)
            handle.write(payload)
        scratch.chmod(PLIST_MODE)
        scratch.replace(path)
    except BaseException:
        if scratch is not None:
            scratch.unlink(missing_ok=True)
        raise


def _store_job(env: Env, job: Job, payload: bytes, state: str) -> Path:
    """Make the folders, unload the old job and write the new file. A failed write is a PlistError."""
    host = env.host
    path = host.plist_path(job.label)
    try:
        host.log_dir.mkdir(parents=True, exist_ok=True)
        host.agents_dir.mkdir(parents=True, exist_ok=True)
        _unload(env, job.label, state)
        _replace_file(path, payload, job.label)
    except OSError as exc:
        raise PlistError(f"{job.label} cannot be stored: {exc}") from exc  # noqa: TRY003 - names the job
    return path


def install_job(env: Env, job: Job, payload: bytes) -> str:
    """Write the property list of the job and load it. The answer is installed or kept-running.

    A job that launchd runs now stays as it is. A refused load, or any exception during it, leaves no file behind.
    """
    state = _launchd_state(env, job.label)
    if state == "running":
        return "kept-running"
    path = _store_job(env, job, payload, state)
    try:
        _checked(env, ["bootstrap", env.host.domain, str(path)])
    except BaseException:
        path.unlink(missing_ok=True)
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


def _install_all(env: Env, jobs: Sequence[Job], dry_run: bool) -> int:
    """Install the jobs in order and print one row for each. One bad property list installs nothing."""
    payloads = [render_plist(env, job) for job in jobs]
    if not dry_run and not env.host.python.exists():
        _say(f"no project Python at {env.host.python}, run `uv sync` in the checkout")
        return EXIT_USAGE
    for job, payload in zip(jobs, payloads, strict=True):
        action = "would-install" if dry_run else install_job(env, job, payload)
        print(json.dumps(_job_row(env, job, action)))
    return EXIT_DONE


def cmd_install(env: Env, args: argparse.Namespace) -> int:
    """Install one job for each session that starts in the next days or is live now."""
    now = env.clock()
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
    return _install_all(env, jobs, args.dry_run)


def cmd_selftest(env: Env, args: argparse.Namespace) -> int:
    """Install one job that fires in a few minutes, records for SELFTEST_RECORD_S and removes itself."""
    fire = ceil_minute(env.clock().astimezone(UTC) + timedelta(minutes=args.in_minutes))
    end = fire + timedelta(seconds=SELFTEST_RECORD_S)
    job = Job(SELFTEST_LABEL, "selftest", None, None, fire, end, f"selftest-{fire:%Y%m%dT%H%MZ}")
    return _install_all(env, [job], args.dry_run)


COMMANDS: dict[str, Callable[[Env, argparse.Namespace], int]] = {"install": cmd_install, "selftest": cmd_selftest}


def _whole_number(low: int, high: int) -> Callable[[str], int]:
    """The argparse check of a count. It takes ASCII digits only, so no sign, no point and no other script."""
    message = f"must be a whole number from {low} to {high}"

    def parse(text: str) -> int:
        if re.fullmatch(r"[0-9]{1,4}", text) is None or not low <= int(text) <= high:
            raise argparse.ArgumentTypeError(message)
        return int(text)

    return parse


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    """Parse the command line. A bad argument exits with code 2 inside argparse."""
    parser = argparse.ArgumentParser(
        prog=f"{PROGRAM}.py", description="Schedule scripts/record_feed.py with launchd, one job for each session."
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    install = commands.add_parser("install", help="install one job for each session in the next days")
    install.add_argument("--days", type=_whole_number(1, MAX_DAYS), default=DEFAULT_DAYS, metavar="N")
    install.add_argument("--dry-run", action="store_true", help="show the jobs, change nothing")
    selftest = commands.add_parser("selftest", help="install one job that fires in a few minutes")
    selftest.add_argument(
        "--in-minutes", type=_whole_number(1, MAX_SELFTEST_MINUTES), default=DEFAULT_SELFTEST_MINUTES, metavar="N"
    )
    selftest.add_argument("--dry-run", action="store_true", help="show the job, change nothing")
    return parser.parse_args(argv)


def real_env() -> Env:
    """The real Mac: launchctl, the Jolpica API, this checkout and the launch agents of the user."""
    host = Host(
        repo=Path(__file__).resolve().parent.parent,
        agents_dir=Path.home() / "Library" / "LaunchAgents",
        uid=os.getuid(),
    )
    return Env(
        host=host,
        clock=lambda: datetime.now(UTC),
        launchctl=run_launchctl,
        fetch=fetch_races,
        sleep=time.sleep,
        tz=None,
    )


def main(argv: Sequence[str] | None = None, env: Env | None = None) -> int:
    """Run one command. A ScheduleError goes to stderr and gives the exit code of its class."""
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        return COMMANDS[args.command](env or real_env(), args)
    except ScheduleError as exc:
        _say(str(exc))
        return exc.exit_code
