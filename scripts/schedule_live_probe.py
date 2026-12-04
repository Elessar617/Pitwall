"""Schedule the live probe with launchd, one job per session.

    uv run python scripts/schedule_live_probe.py install            # each session in the next 7 days
    uv run python scripts/schedule_live_probe.py install --dry-run  # show the jobs, change nothing
    uv run python scripts/schedule_live_probe.py status
    uv run python scripts/schedule_live_probe.py selftest           # prove the launchd chain in about 2 minutes
    uv run python scripts/schedule_live_probe.py uninstall

A job is a launchd user agent: one property list in ~/Library/LaunchAgents
named dev.pitwall.live-probe.<session key>. launchd starts the job 20 minutes
before the session, so a run needs no terminal and no person, only a Mac that
is on. A Mac that is asleep at that minute runs the job when it wakes. A Mac
that is off misses the job.

The job runs `run-job`, which holds the Mac awake, runs scripts/live_probe.py
and then removes its own job. launchd repeats a calendar job each year, so
each job also carries an expiry. After the expiry the job removes itself and
does not run the probe.

`run-job` reads the OpenF1 login from the macOS Keychain and gives it to the
probe in a mapping (see live_probe_keychain.py). The environment of the job
never holds the login, so no child process gets it. A job that finds no login
runs the probe without a login, and one line on stderr says so.
check_openf1_login.py checks the stored login.

launchd reads the start time as local wall-clock time. After a time-zone
change, run `install` again.

Each command prints one JSON line per job on stdout. The probe output of a
job goes to data/live-validation/logs/<label>.out.log. Exit codes:

    0  done
    1  launchd refused a job, a job could not be stored, or status found a bad job
    2  usage
    3  nothing to do: no session in the window, or the job expired
    4  OpenF1 could not be read
    70 internal error: a crash, with its traceback on stderr

`run-job` returns the exit code of the probe (see live_probe_checks.py).
"""

import argparse
import contextlib
import json
import os
import plistlib
import re
import subprocess
import sys
import tempfile
import time
import traceback
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any, Protocol
from xml.parsers.expat import ExpatError

import httpx
import live_probe
import live_probe_keychain
from live_probe_checks import DENIED_STATUSES

from pitwall import __version__
from pitwall.http_cap import require_bounded_coding
from pitwall.openf1 import BASE_URL, OpenF1Error, Session, parse_sessions
from pitwall.openf1.live import LIVE_OVERRUN_GRACE_S

EXIT_DONE = 0
EXIT_LAUNCHD = 1
EXIT_USAGE = 2
EXIT_NOTHING = 3
EXIT_OPENF1 = 4
EXIT_INTERNAL = 70
# `launchctl print` exits with 113 when launchd holds no such service (measured on macOS 27.0.1).
LAUNCHD_NO_SERVICE = 113

LABEL_PREFIX = "dev.pitwall.live-probe"
# A label becomes a file name and a launchctl target, so nothing outside this shape is accepted.
LABEL_PATTERN = re.compile(r"dev\.pitwall\.live-probe\.[A-Za-z0-9-]+")
SELFTEST_LABEL = f"{LABEL_PREFIX}.selftest"
LAUNCHCTL = "/bin/launchctl"
CAFFEINATE = "/usr/bin/caffeinate"
LEAD_S = 20 * 60.0
OUTAGE_AFTER_S = 10 * 60.0
OUTAGE_FOR_S = 45.0
REJOIN_AFTER_S = 25 * 60.0
DEFAULT_DAYS = 7
MAX_DAYS = 30
MAX_JOBS = 12
SELFTEST_EXPIRY_S = 3600.0
SELFTEST_PROBE_ARGS = ("--run-now", "--max-duration=90", "--watch-interval=30")
UNLOAD_ATTEMPTS = 20
UNLOAD_PAUSE_S = 0.25
LAUNCHCTL_TIMEOUT_S = 30.0
KEEPER_STOP_S = 5.0
FETCH_TIMEOUT_S = 20.0
MAX_BODY_BYTES = 5_000_000
MAX_SESSION_S = 12 * 3600
NAME_MAX_CHARS = 60


class ScheduleError(Exception):
    """A failure the command line reports on stderr with its own exit code."""

    exit_code = EXIT_LAUNCHD


class LaunchdError(ScheduleError):
    """launchctl could not run, or launchd refused what it asked."""


class PlistError(ScheduleError):
    """A job has a value that a property list cannot store."""


class FetchError(ScheduleError):
    """OpenF1 did not give a usable session list."""

    exit_code = EXIT_OPENF1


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
    def script(self) -> Path:
        return self.repo / "scripts" / "schedule_live_probe.py"

    @property
    def log_dir(self) -> Path:
        return self.repo / "data" / "live-validation" / "logs"

    @property
    def domain(self) -> str:
        return f"gui/{self.uid}"

    def plist_path(self, label: str) -> Path:
        return self.agents_dir / f"{label}.plist"


@dataclass(frozen=True)
class Job:
    """One probe run that launchd starts."""

    label: str
    title: str
    fire_at: datetime
    not_after: datetime
    probe_args: tuple[str, ...]


class ProbeMain(Protocol):
    """The entry of the probe: its arguments, and the variables it reads its login from."""

    def __call__(self, argv: Sequence[str], *, environ: Mapping[str, str]) -> int: ...


@dataclass(frozen=True)
class Env:
    """Each outside thing the scheduler touches, so a test can replace it."""

    host: Host
    clock: Callable[[], datetime]
    launchctl: Callable[[Sequence[str]], subprocess.CompletedProcess[str]]
    fetch: Callable[[int], list[Session]]
    probe_main: ProbeMain
    keep_awake: Callable[[], AbstractContextManager[None]]
    sleep: Callable[[float], None]
    tz: tzinfo | None = None
    # The two defaults are for a test: a Keychain with no login, and no variables. real_env() gives the real ones.
    read_login: live_probe_keychain.ReadLogin = dict
    environ: Mapping[str, str] = field(default_factory=dict)


def _ceil_minute(moment: datetime) -> datetime:
    floor = moment.replace(second=0, microsecond=0)
    return floor if floor == moment else floor + timedelta(minutes=1)


def clean_session_name(name: str) -> str:
    """Make an OpenF1 session name fit for a title and a property list."""
    # Any space character, even a non-printable one such as a newline, becomes a plain space first.
    spaced = "".join(" " if char.isspace() else char for char in name)
    printable = "".join(char for char in spaced if char.isprintable())
    return " ".join(printable.split())[:NAME_MAX_CHARS].strip() or "session"


def session_job(session: Session, tier: str) -> Job:
    """The job for one session: start early, drill an outage and a rejoin, expire when the app stops polling."""
    start = session.date_start.astimezone(UTC)
    end = session.date_end.astimezone(UTC)
    name = clean_session_name(session.session_name)
    outage_at = start + timedelta(seconds=OUTAGE_AFTER_S)
    rejoin_at = start + timedelta(seconds=REJOIN_AFTER_S)
    return Job(
        label=f"{LABEL_PREFIX}.{session.session_key}",
        title=name,
        fire_at=start - timedelta(seconds=LEAD_S),
        not_after=end + timedelta(seconds=LIVE_OVERRUN_GRACE_S),
        # The name comes from OpenF1 and is cleaned above. The = form keeps a name that starts with a dash a value.
        probe_args=(
            f"--expect-session={session.session_key}",
            f"--expect-name={name}",
            f"--expect-start={start.isoformat()}",
            f"--expect-end={end.isoformat()}",
            f"--tier={tier}",
            f"--outage-at={outage_at.isoformat()}",
            f"--outage-for={OUTAGE_FOR_S:g}",
            f"--rejoin-at={rejoin_at.isoformat()}",
        ),
    )


def _is_plausible(session: Session) -> bool:
    length_s = (session.date_end - session.date_start).total_seconds()
    return 0 < length_s <= MAX_SESSION_S


def implausible_sessions(sessions: Sequence[Session], now: datetime, days: int) -> list[Session]:
    """The sessions in the window whose times no real session has, in start order."""
    horizon = now + timedelta(days=days)
    earliest = now - timedelta(seconds=MAX_SESSION_S)
    ordered = sorted(sessions, key=lambda item: item.date_start)
    return [item for item in ordered if not _is_plausible(item) and earliest <= item.date_start <= horizon]


def plan_jobs(sessions: Sequence[Session], now: datetime, days: int, tier: str) -> list[Job]:
    """One job per session that the app can still show and that starts inside the window, in start order."""
    horizon = now + timedelta(days=days)
    # launchd has no year field, so a start time in the past waits a year. A
    # session that is already live starts at the next whole minute instead,
    # with at least 60 s for launchd to load the job first.
    soonest = _ceil_minute(now + timedelta(seconds=60))
    jobs = []
    for session in sorted(sessions, key=lambda item: item.date_start):
        if not _is_plausible(session):
            continue
        job = session_job(session, tier)
        # A job that could only fire after its own expiry would never run.
        if job.not_after <= now or session.date_start > horizon or soonest >= job.not_after:
            continue
        jobs.append(replace(job, fire_at=max(job.fire_at, soonest)))
    return jobs


def calendar_interval(fire_at: datetime, tz: tzinfo | None = None) -> dict[str, int]:
    """The launchd start time; launchd reads it as local wall-clock time."""
    local = fire_at.astimezone(tz)
    return {"Month": local.month, "Day": local.day, "Hour": local.hour, "Minute": local.minute}


def build_plist(job: Job, host: Host, tz: tzinfo | None = None) -> dict[str, Any]:
    """The property list of one job. Python is the job's own process, so a logout signal reaches the probe."""
    return {
        "Label": job.label,
        "ProgramArguments": [
            str(host.python),
            str(host.script),
            "run-job",
            job.label,
            f"--not-after={job.not_after.isoformat()}",
            "--",
            *job.probe_args,
        ],
        "StartCalendarInterval": calendar_interval(job.fire_at, tz),
        "WorkingDirectory": str(host.repo),
        "StandardOutPath": str(host.log_dir / f"{job.label}.out.log"),
        "StandardErrorPath": str(host.log_dir / f"{job.label}.err.log"),
        "KeepAlive": False,
        "LaunchOnlyOnce": True,
    }


def _status_problem(status: int) -> str | None:
    if status == 200:
        return None
    if status in DENIED_STATUSES:
        return (
            f"OpenF1 answered HTTP {status}. It refuses requests without a login while a session is live. "
            "Run this again after the session."
        )
    return f"OpenF1 answered HTTP {status}"


def _get_sessions_body(year: int, transport: httpx.BaseTransport | None) -> tuple[int, bytes]:
    """Ask OpenF1 for one season; give back the status and a body of at most MAX_BODY_BYTES."""
    # Only gzip and deflate have a growth bound that require_bounded_coding accepts, so the request asks for those two.
    headers = {"User-Agent": f"pitwall/{__version__}", "Accept-Encoding": "gzip, deflate"}
    chunks: list[bytes] = []
    size = 0
    try:
        with (
            httpx.Client(transport=transport, timeout=FETCH_TIMEOUT_S, headers=headers) as client,
            client.stream("GET", f"{BASE_URL}/sessions", params={"year": year}) as response,
        ):
            if response.status_code != 200:
                return response.status_code, b""
            require_bounded_coding(response, response.request)
            # Bound: the loop stops at the first chunk that takes the body past MAX_BODY_BYTES.
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > MAX_BODY_BYTES:
                    raise FetchError(f"OpenF1 sent a session list that is too large (over {MAX_BODY_BYTES} bytes)")  # noqa: TRY003 - names the limit
                chunks.append(chunk)
            return response.status_code, b"".join(chunks)
    except httpx.RequestError as exc:
        raise FetchError(f"cannot reach OpenF1: {exc}") from exc  # noqa: TRY003 - names the failed step


def fetch_sessions(year: int, transport: httpx.BaseTransport | None = None) -> list[Session]:
    """Read the sessions of one season from OpenF1, without the cancelled ones."""
    status, body = _get_sessions_body(year, transport)
    if status == 404:
        # OpenF1 answers 404 for an empty result; the app's client reads it the same way.
        return []
    problem = _status_problem(status)
    if problem is not None:
        raise FetchError(problem)
    try:
        rows = json.loads(body)
        if isinstance(rows, list):
            rows = [row for row in rows if not (isinstance(row, dict) and row.get("is_cancelled"))]
        sessions = parse_sessions(rows)
    except (ValueError, RecursionError, OpenF1Error) as exc:
        raise FetchError(f"OpenF1 sent an unusable session list: {exc}") from exc  # noqa: TRY003 - names the cause
    return sessions


def run_launchctl(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run one launchctl command and give back its exit code and output."""
    command = [LAUNCHCTL, *args]
    try:
        done = subprocess.run(  # noqa: S603 - fixed program, no shell; the arguments are fixed verbs, the numeric uid, checked labels
            command, capture_output=True, text=True, timeout=LAUNCHCTL_TIMEOUT_S, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LaunchdError(f"cannot run launchctl: {exc}") from exc  # noqa: TRY003 - names the failed step
    return done


@contextlib.contextmanager
def caffeinate(popen: Callable[..., Any] = subprocess.Popen) -> Iterator[None]:
    """Hold the Mac awake for the block.

    caffeinate -w watches this process and exits with it, so a crash here
    cannot leave the Mac held awake.
    """
    keeper = None
    try:
        keeper = popen([CAFFEINATE, "-is", "-w", str(os.getpid())], stdin=subprocess.DEVNULL)
    except OSError as exc:
        # The probe result is worth more than the hold, so the block runs without it.
        print(f"schedule_live_probe: cannot start caffeinate, the probe runs without the hold: {exc}", file=sys.stderr)
    try:
        yield
    finally:
        if keeper is not None:
            _stop_keeper(keeper)


def _stop_keeper(keeper: Any) -> None:
    """Stop caffeinate. A failure here is reported and never replaces what the block did."""
    try:
        keeper.terminate()
        try:
            keeper.wait(timeout=KEEPER_STOP_S)
        except subprocess.TimeoutExpired:
            keeper.kill()
            keeper.wait(timeout=KEEPER_STOP_S)
    except (OSError, subprocess.TimeoutExpired) as exc:
        # caffeinate -w exits with this process, so a keeper left behind cannot hold the Mac awake for long.
        print(f"schedule_live_probe: cannot stop caffeinate: {exc}", file=sys.stderr)


def _launchd_state(env: Env, label: str) -> str:
    """One of absent, idle or running, as launchd reports the job now.

    Only the no-such-service code means absent. Any other failure raises, so a
    job that launchd holds never reads as absent.
    """
    done = env.launchctl(["print", f"{env.host.domain}/{label}"])
    if done.returncode == LAUNCHD_NO_SERVICE:
        return "absent"
    if done.returncode != 0:
        detail = done.stderr.strip()
        raise LaunchdError(f"cannot read the state of {label} from launchd ({done.returncode}): {detail}")  # noqa: TRY003 - names the job
    running = any(line.strip() == "state = running" for line in done.stdout.splitlines())
    return "running" if running else "idle"


def _checked(env: Env, args: Sequence[str]) -> None:
    done = env.launchctl(args)
    if done.returncode != 0:
        detail = done.stderr.strip()
        raise LaunchdError(f"launchctl {' '.join(args)} failed ({done.returncode}): {detail}")  # noqa: TRY003 - names the command


def _unload(env: Env, label: str, state: str | None = None) -> None:
    """Take a loaded job out of launchd and wait until launchd lets go of it."""
    if (state or _launchd_state(env, label)) == "absent":
        return
    _checked(env, ["bootout", f"{env.host.domain}/{label}"])
    # launchd answers a bootout before the job is gone, and a bootstrap in that
    # gap fails. Bound: UNLOAD_ATTEMPTS checks, UNLOAD_PAUSE_S apart (5 s in all).
    for _ in range(UNLOAD_ATTEMPTS):
        if _launchd_state(env, label) == "absent":
            return
        env.sleep(UNLOAD_PAUSE_S)
    raise LaunchdError(f"launchd still holds {label} after the bootout")  # noqa: TRY003 - names the job


def render_plist(env: Env, job: Job) -> bytes:
    """The bytes of the property list of one job, or a PlistError that names the job."""
    try:
        return plistlib.dumps(build_plist(job, env.host, env.tz))
    except (TypeError, ValueError) as exc:
        raise PlistError(f"{job.label} cannot be stored in a property list: {exc}") from exc  # noqa: TRY003 - names the job


def _replace_file(path: Path, payload: bytes, label: str) -> None:
    """Put the payload at the path in one step, through a private scratch file that never outlives a failure."""
    scratch: Path | None = None
    try:
        # launchd loads *.plist at login, so the half-written file has another suffix.
        # The temporary file gets a random name and mode 0600, and the create fails if the name exists.
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=f"{label}.", suffix=".scratch", delete=False
        ) as handle:
            scratch = Path(handle.name)
            handle.write(payload)
        scratch.replace(path)
    except BaseException:
        if scratch is not None:
            scratch.unlink(missing_ok=True)
        raise


def install_job(env: Env, job: Job) -> str:
    """Write the property list of the job and load it; a refused load leaves no file behind.

    A job that launchd is running now stays as it is, and the answer is kept-running.
    """
    host = env.host
    state = _launchd_state(env, job.label)
    if state == "running":
        return "kept-running"
    payload = render_plist(env, job)
    host.log_dir.mkdir(parents=True, exist_ok=True)
    host.agents_dir.mkdir(parents=True, exist_ok=True)
    _unload(env, job.label, state)
    path = host.plist_path(job.label)
    _replace_file(path, payload, job.label)
    try:
        _checked(env, ["bootstrap", host.domain, str(path)])
    except LaunchdError:
        path.unlink()
        raise
    return "installed"


def remove_job(env: Env, label: str) -> None:
    """Delete the property list of the job, then take the job out of launchd.

    The order matters for a job that removes itself: launchd stops the calling
    process at the bootout, so the file must be gone before it.
    """
    env.host.plist_path(label).unlink(missing_ok=True)
    _unload(env, label)


def uninstall_job(env: Env, label: str) -> str:
    """Take the job out of launchd, then delete its file; the answer is removed or absent.

    The order matters for a failed unload: the file stays, so the next
    uninstall still lists the job.
    """
    state = _launchd_state(env, label)
    _unload(env, label, state)
    path = env.host.plist_path(label)
    had_file = path.exists()
    path.unlink(missing_ok=True)
    return "removed" if had_file or state != "absent" else "absent"


def installed_labels(host: Host) -> list[str]:
    """The live-probe jobs that have a property list, and no other launch agent."""
    names = (path.stem for path in host.agents_dir.glob(f"{LABEL_PREFIX}.*.plist"))
    return sorted(name for name in names if LABEL_PATTERN.fullmatch(name))


def _emit(**row: Any) -> None:
    print(json.dumps(row))


def _flag_value(program: Sequence[str], flag: str) -> str | None:
    return next((item.split("=", 1)[1] for item in program if item.startswith(f"{flag}=")), None)


def _install_all(env: Env, jobs: Sequence[Job], dry_run: bool) -> int:
    if not dry_run and not env.host.python.exists():
        print(f"schedule_live_probe: no Python at {env.host.python}; run `uv sync` in the checkout", file=sys.stderr)
        return EXIT_USAGE
    # Serialize every job first, so one bad job installs nothing.
    for job in jobs:
        render_plist(env, job)
    for job in jobs:
        action = "would-install" if dry_run else install_job(env, job)
        _emit(
            action=action,
            label=job.label,
            title=job.title,
            fires_local=job.fire_at.astimezone(env.tz).isoformat(timespec="minutes"),
            expires=job.not_after.isoformat(),
        )
    return EXIT_DONE


def cmd_install(env: Env, args: argparse.Namespace) -> int:
    """Schedule one probe run for each session in the next days."""
    now = env.clock()
    years = sorted({now.year, (now + timedelta(days=args.days)).year})
    sessions = [session for year in years for session in env.fetch(year)]
    for odd in implausible_sessions(sessions, now, args.days):
        print(
            f"schedule_live_probe: skipping session {odd.session_key}: implausible times "
            f"({odd.date_start.isoformat()} to {odd.date_end.isoformat()})",
            file=sys.stderr,
        )
    jobs = plan_jobs(sessions, now, args.days, args.tier)
    if not jobs:
        print(f"schedule_live_probe: no session starts in the next {args.days} days", file=sys.stderr)
        return EXIT_NOTHING
    if len(jobs) > MAX_JOBS:
        crowd = f"{len(jobs)} sessions start in the next {args.days} days"
        print(f"schedule_live_probe: {crowd}; the limit is {MAX_JOBS} jobs, so use a smaller --days", file=sys.stderr)
        return EXIT_USAGE
    return _install_all(env, jobs, args.dry_run)


def cmd_selftest(env: Env, args: argparse.Namespace) -> int:
    """Schedule one short smoke run a few minutes ahead, to prove the launchd chain."""
    fire_at = _ceil_minute(env.clock() + timedelta(minutes=args.in_minutes))
    job = Job(
        label=SELFTEST_LABEL,
        title="selftest",
        fire_at=fire_at,
        not_after=fire_at + timedelta(seconds=SELFTEST_EXPIRY_S),
        probe_args=SELFTEST_PROBE_ARGS,
    )
    return _install_all(env, [job], args.dry_run)


def _status_row(env: Env, label: str) -> dict[str, Any]:
    """The status of one job, or an error row when its property list cannot be read."""
    try:
        with env.host.plist_path(label).open("rb") as handle:
            plist = plistlib.load(handle)
        when = plist["StartCalendarInterval"]
        program = plist["ProgramArguments"]
        fires_local = f"{when['Month']:02d}-{when['Day']:02d} {when['Hour']:02d}:{when['Minute']:02d}"
        runnable = Path(program[0]).exists() and Path(program[1]).exists()
        title = _flag_value(program, "--expect-name")
        expires = _flag_value(program, "--not-after")
    except (OSError, ValueError, ExpatError, KeyError, IndexError, TypeError):
        return {"label": label, "error": "unreadable property list"}
    try:
        loaded = _launchd_state(env, label) != "absent"
    except LaunchdError as exc:
        return {"label": label, "error": str(exc)}
    return {
        "label": label,
        "title": title,
        "loaded": loaded,
        "fires_local": fires_local,
        "expires": expires,
        "runnable": runnable,
    }


def cmd_status(env: Env, args: argparse.Namespace) -> int:
    """Print one line per installed job; a job that cannot be read gives exit code 1."""
    broken = False
    for label in installed_labels(env.host):
        row = _status_row(env, label)
        broken = broken or "error" in row
        _emit(**row)
    return EXIT_LAUNCHD if broken else EXIT_DONE


def cmd_uninstall(env: Env, args: argparse.Namespace) -> int:
    """Remove the named jobs, or every live-probe job; one failed job does not stop the others."""
    failed = False
    for label in args.labels or installed_labels(env.host):
        try:
            action = "would-remove" if args.dry_run else uninstall_job(env, label)
        except (LaunchdError, OSError) as exc:
            print(f"schedule_live_probe: {label}: {exc}", file=sys.stderr)
            failed = True
            continue
        _emit(action=action, label=label)
    return EXIT_LAUNCHD if failed else EXIT_DONE


def _probe_variables(env: Env) -> Mapping[str, str]:
    """The variables for the probe: those of this process, plus the stored OpenF1 login.

    The login goes to the probe in a mapping. The environment of this process
    never holds it, so no child process (caffeinate, launchctl, git) gets it.

    The probe result is worth more than the login, so a run without a login
    goes on. One line on stderr gives the cause, because OpenF1 can refuse the run.
    """
    try:
        variables = live_probe_keychain.probe_environ(env.environ, env.read_login)
    except live_probe_keychain.KeychainError as exc:
        print(
            f"schedule_live_probe: cannot read the OpenF1 login from the Keychain: {exc}. "
            "The probe runs without a login.",
            file=sys.stderr,
        )
        return env.environ
    if not live_probe_keychain.holds_login_value(variables):
        print(
            "schedule_live_probe: the environment and the Keychain hold no OpenF1 login. "
            "The probe runs without a login.",
            file=sys.stderr,
        )
    return variables


def cmd_run_job(env: Env, args: argparse.Namespace) -> int:
    """What launchd starts: run the probe unless the job expired, then remove the job."""
    try:
        if env.clock() > args.not_after:
            expiry = args.not_after.isoformat()
            print(f"schedule_live_probe: {args.label} expired at {expiry}; the probe did not run", file=sys.stderr)
            return EXIT_NOTHING
        with env.keep_awake():
            return env.probe_main(args.probe_args, environ=_probe_variables(env))
    finally:
        # Under launchd the bootout inside remove_job stops this process, so
        # the probe's report line must reach the log file first.
        sys.stdout.flush()
        sys.stderr.flush()
        _remove_after_run(env, args.label)


def _remove_after_run(env: Env, label: str) -> None:
    """Remove the finished job. A failure goes to stderr and never replaces what the run returned or raised."""
    try:
        remove_job(env, label)
    except (LaunchdError, OSError) as exc:
        print(f"schedule_live_probe: {label}: cannot remove the job after the run: {exc}", file=sys.stderr)


COMMANDS: dict[str, Callable[[Env, argparse.Namespace], int]] = {
    "install": cmd_install,
    "selftest": cmd_selftest,
    "status": cmd_status,
    "uninstall": cmd_uninstall,
    "run-job": cmd_run_job,
}


def _label(text: str) -> str:
    if LABEL_PATTERN.fullmatch(text) is None:
        raise argparse.ArgumentTypeError(f"not a live-probe job label: {text}")  # noqa: TRY003 - argparse prints it
    return text


def _split_probe_args(argv: Sequence[str]) -> tuple[list[str], list[str]]:
    """Cut the command line at the first bare --; what follows belongs to the probe."""
    items = list(argv)
    if "--" not in items:
        return items, []
    cut = items.index("--")
    return items[:cut], items[cut + 1 :]


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    """Parse the command line; an unusable argument exits with code 2."""
    own, probe_args = _split_probe_args(argv)
    parser = argparse.ArgumentParser(
        prog="schedule_live_probe.py",
        description="Schedule scripts/live_probe.py with launchd, one job per session.",
        epilog=(
            "exit codes: 0 done, 1 launchd refused a job or a job could not be stored, 2 usage, "
            "3 nothing to do, 4 OpenF1 could not be read, 70 internal error"
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    install = commands.add_parser("install", help="schedule the probe for each session in the next days")
    install.add_argument("--days", type=int, default=DEFAULT_DAYS, choices=range(1, MAX_DAYS + 1), metavar="N")
    install.add_argument("--tier", choices=sorted(live_probe.TIERS), default="free", help="OpenF1 rate-limit tier")
    install.add_argument("--dry-run", action="store_true", help="show the jobs, change nothing")
    selftest = commands.add_parser("selftest", help="schedule one smoke run a few minutes ahead")
    selftest.add_argument("--in-minutes", type=int, default=2, choices=range(1, 61), metavar="N")
    selftest.add_argument("--dry-run", action="store_true", help="show the job, change nothing")
    commands.add_parser("status", help="list the installed jobs")
    uninstall = commands.add_parser("uninstall", help="remove the installed jobs")
    uninstall.add_argument("labels", nargs="*", type=_label, metavar="LABEL", help="default: every live-probe job")
    uninstall.add_argument("--dry-run", action="store_true", help="show the jobs, change nothing")
    run = commands.add_parser("run-job", help="what launchd starts: run the probe, then remove the job")
    run.add_argument("label", type=_label, metavar="LABEL")
    run.add_argument("--not-after", type=live_probe.utc_time, required=True, metavar="ISO")
    args = parser.parse_args(own)
    args.probe_args = probe_args
    return args


def real_env() -> Env:
    """The real Mac: launchctl, caffeinate, the OpenF1 API and this checkout."""
    host = Host(
        repo=Path(__file__).resolve().parent.parent,
        agents_dir=Path.home() / "Library" / "LaunchAgents",
        uid=os.getuid(),
    )
    return Env(
        host=host,
        clock=lambda: datetime.now(UTC),
        launchctl=run_launchctl,
        fetch=fetch_sessions,
        probe_main=live_probe.main,
        keep_awake=caffeinate,
        sleep=time.sleep,
        read_login=live_probe_keychain.stored_login,
        environ=os.environ,
    )


def main(argv: Sequence[str] | None = None, env: Env | None = None) -> int:
    """Run one command; a failure goes to stderr with the exit code its class documents, and a crash exits 70."""
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if env is None and sys.platform != "darwin":
        print(
            "schedule_live_probe: launchd is a macOS service; on another system, "
            "start scripts/live_probe.py from cron or a systemd timer",
            file=sys.stderr,
        )
        return EXIT_USAGE
    try:
        code = COMMANDS[args.command](env or real_env(), args)
    except ScheduleError as exc:
        print(f"schedule_live_probe: {exc}", file=sys.stderr)
        return exc.exit_code
    except Exception:  # Last resort: Python would exit 1, which means a refused job here.
        traceback.print_exc()
        return EXIT_INTERNAL
    return code


if __name__ == "__main__":
    sys.exit(main())
