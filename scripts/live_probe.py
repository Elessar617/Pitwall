"""Unattended live-session probe for Pitwall.

Runs the real app headlessly against OpenF1 while a session is live, records
every OpenF1 request and every status the live screen shows, and writes one
verdict per row of ship/live-validation-checklist.md.

    uv run python scripts/live_probe.py --expect-session 11429 \
        --expect-start 2026-12-04T09:30:00+00:00 --expect-end 2026-12-04T10:30:00+00:00
    uv run python scripts/live_probe.py --analyze data/live-validation/<run>

scripts/schedule_live_probe.py installs one launchd job per session that runs
this script, so a run needs no terminal and no person.

Each run writes one directory under data/live-validation/:

    ledger.jsonl   every record, appended as it happens
    summary.json   the verdicts and the request statistics
    REPORT.md      the same, for a person
    pitwall.db     the app's season cache for this run

On completion stdout carries one JSON line: {"exit_code": N, "report": PATH}.
Exit codes are documented in live_probe_checks.py.
"""

import argparse
import asyncio
import json
import math
import os
import signal
import subprocess
import sys
import threading
import traceback
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

import httpx
from live_probe_checks import (
    DENIED_STATUSES,
    EXIT_INTERNAL,
    EXIT_MEANINGS,
    EXIT_USAGE,
    FREE_LIMITS,
    SPONSOR_LIMITS,
    Limits,
    Record,
    Summary,
    analyze,
    classify_status,
)
from live_probe_ledger import DETAIL_LIMIT as DETAIL_LIMIT
from live_probe_ledger import MAX_RECORDS as MAX_RECORDS
from live_probe_ledger import Ledger, Outage, RecordingTransport, clean_text, read_ledger
from live_probe_report import render_markdown
from textual.app import ScreenStackError
from textual.css.query import NoMatches
from textual.widgets import DataTable, Static

import pitwall
from pitwall.app import PitwallApp
from pitwall.config import AppConfig, default_season
from pitwall.openf1 import (
    CredentialsError,
    OpenF1Client,
    OpenF1Credentials,
    OpenF1Error,
    OpenF1HttpError,
    OpenF1NetworkError,
    OpenF1RateLimitedError,
    credentials_from_env,
)
from pitwall.openf1.live import LIVE_OVERRUN_GRACE_S, session_window
from pitwall.openf1.pacer import RequestPacer

SAMPLE_INTERVAL_S = 5.0
HEARTBEAT_S = 30.0
WATCH_INTERVAL_S = 60.0
MIN_WATCH_INTERVAL_S = 30.0
DENIED_STOP_S = 300.0
END_MARGIN_S = 300.0
MAX_RUNS = 6
DEFAULT_MAX_DURATION_S = 4 * 3600.0
MAX_DURATION_S = 6 * 3600.0
DEFAULT_MAX_MEDIAN_LAG_S = 120.0
MAX_WATCH_INTERVAL_S = 600.0
BACKSTOP_GRACE_S = 120.0
WATCHDOG_GRACE_S = 300.0
GIT_TIMEOUT_S = 5
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM)
SCREEN_SIZE = (120, 40)
DEFAULT_OUT_DIR = Path("data/live-validation")
TERMINAL_STATES = frozenset(
    {
        "unreachable",
        "no_session",
        "upcoming",
        "session_ended",
        "not_live",
        "refused",
        "login_failed",
        "stopped_refused",
    }
)
REFUSAL_STATES = frozenset({"refused", "login_failed", "stopped_refused"})
TIERS: dict[str, Limits] = {"free": FREE_LIMITS, "sponsor": SPONSOR_LIMITS}
Window = tuple[datetime | None, datetime | None]


@dataclass(frozen=True)
class Plan:
    """When the probe stops, how often it polls for a session, and when it rejoins."""

    deadline: datetime
    watch_interval_s: float = WATCH_INTERVAL_S
    rejoin_at: datetime | None = None
    run_first: bool = False


@dataclass
class Probe:
    """What one probe run shares: the ledger, the recording transport, time, and the app builder."""

    ledger: Ledger
    transport: RecordingTransport
    clock: Callable[[], datetime]
    sleep: Callable[[float], Awaitable[None]]
    app_factory: Callable[[], PitwallApp]
    outage_events: set[str] = field(default_factory=set)
    # Set by probe_session. Every sleep the probe or the watch client makes stops there.
    deadline: datetime | None = None
    credentials: OpenF1Credentials | None = None
    # One request budget for the watch client and for every app the probe runs. It reads the probe clock.
    pacer: RequestPacer | None = None

    def __post_init__(self) -> None:
        if self.pacer is None:
            self.pacer = RequestPacer(clock=lambda: self.clock().timestamp())


async def bounded_sleep(probe: Probe, seconds: float) -> None:
    """Sleep at most until the probe deadline, so no wait carries the probe past it."""
    if probe.deadline is not None:
        seconds = min(seconds, (probe.deadline - probe.clock()).total_seconds())
    await probe.sleep(max(0.0, seconds))


def make_app_factory(
    transport: httpx.AsyncBaseTransport,
    *,
    db_path: str,
    clock: Callable[[], datetime] | None = None,
    app_sleep: Callable[[float], Awaitable[None]] | None = None,
    jolpica_transport: httpx.AsyncBaseTransport | None = None,
) -> Callable[[], PitwallApp]:
    """Build the app as `pitwall --live` does, with its OpenF1 traffic routed through the recorder.

    The optional arguments exist for tests; a real run leaves them unset, so the
    app uses the wall clock, real sleeps, and the real season API.
    """

    def factory() -> PitwallApp:
        season = default_season(clock() if clock is not None else None)
        return PitwallApp(
            config=AppConfig(season=season, live=True, db_path=db_path),
            transport=jolpica_transport,
            now=clock,
            replay_sleep=app_sleep,
            openf1_transport=transport,
            openf1_sleep=app_sleep,
        )

    return factory


def _event(probe: Probe, name: str, run: int, **extra: Any) -> Record:
    return {"kind": "event", "ts": probe.clock().isoformat(), "name": name, "run": run, **extra}


def error_detail(exc: Exception) -> str:
    """Name an error for the ledger: one line, no control character, no home directory, capped."""
    home = str(Path.home())
    text = f"{type(exc).__name__}: {exc}"
    # Guard: replacing a one-character home such as "/" would garble the text.
    if len(home) > 1:
        text = text.replace(home, "~")
    return clean_text(text, DETAIL_LIMIT)


def _classify_error(exc: OpenF1Error) -> tuple[str, int | None]:
    if isinstance(exc, OpenF1HttpError):
        return ("denied" if exc.status in DENIED_STATUSES else "error"), exc.status
    if isinstance(exc, OpenF1NetworkError):
        return "unreachable", None
    if isinstance(exc, OpenF1RateLimitedError):
        return "rate_limited", None
    return "error", None


async def watch_once(probe: Probe) -> str:
    """Ask OpenF1 for the latest session through the app's own client and classify the answer.

    The outcome is the app's own window verdict ("open", "upcoming", "ended")
    or the reason there is none ("denied", "unreachable", "rate_limited",
    "empty", "error").
    """
    probe.transport.phase = "watch"
    record: Record = {
        "kind": "watch",
        "ts": probe.clock().isoformat(),
        "outcome": "error",
        "session_key": None,
        "session_name": None,
        "http_status": None,
    }
    try:
        async with OpenF1Client(
            transport=probe.transport,
            sleep=lambda seconds: bounded_sleep(probe, seconds),
            credentials=probe.credentials,
            pacer=probe.pacer,
        ) as client:
            sessions = await client.get_sessions("latest")
    except OpenF1Error as exc:
        record["outcome"], record["http_status"] = _classify_error(exc)
    else:
        if sessions:
            session = sessions[-1]
            record["outcome"] = session_window(session, probe.clock())
            record["session_key"] = session.session_key
            record["session_name"] = session.session_name
        else:
            record["outcome"] = "empty"
    probe.ledger.add(record)
    return record["outcome"]


def sample_screen(app: PitwallApp, run: int, moment: datetime, previous: str | None) -> Record:
    """Read what the live screen shows right now."""
    record: Record = {
        "kind": "sample",
        "run": run,
        "ts": moment.isoformat(),
        "status": None,
        "changed": False,
        "table_shown": False,
        "table_rows": 0,
        "map_shown": False,
        "map_caption": "",
    }
    try:
        screen = app.screen
        status = str(screen.query_one("#live-status", Static).content)
        table = screen.query_one("#live-table", DataTable)
        map_widget = screen.query_one("#live-map", Static)
    except (NoMatches, ScreenStackError):
        # The live screen is not mounted yet, or Textual has no screen at
        # start-up or shutdown. The next sample reads it.
        return record
    record.update(
        status=status,
        changed=status != previous,
        table_shown=bool(table.display),
        table_rows=table.row_count,
        map_shown=bool(map_widget.display),
        map_caption=str(map_widget.border_subtitle or ""),
    )
    return record


def _mark_outage(probe: Probe, run: int, now: datetime) -> None:
    """Record the start at a sample inside the outage and the end at the first sample after it, once each.

    A window that passed with no sample inside it leaves no event: the drill
    never ran, and the report must not call that a failure.
    """
    outage = probe.transport.outage
    if outage is None:
        return
    if "outage_start" not in probe.outage_events and outage.covers(now):
        probe.outage_events.add("outage_start")
        probe.ledger.add(_event(probe, "outage_start", run))
    if "outage_start" in probe.outage_events and "outage_end" not in probe.outage_events and now >= outage.end:
        probe.outage_events.add("outage_end")
        probe.ledger.add(_event(probe, "outage_end", run))


def _stop_reason(probe: Probe, app: PitwallApp, status: str | None, now: datetime) -> str | None:
    """Decide whether the run is over: the app stopped, or OpenF1 has refused it for too long."""
    if app.return_code is not None:
        return "exited"
    state = classify_status(status) if status is not None else None
    if state == "ended":
        return "ended"
    if state in TERMINAL_STATES:
        return "stopped"
    refused_since = probe.transport.denied_since
    # Guard: a refused app would poll a closed door for hours. Five minutes is
    # enough evidence of what the app shows, so the run stops polling.
    if refused_since is not None and (now - refused_since).total_seconds() >= DENIED_STOP_S:
        return "access_denied"
    return None


async def _sample_until(probe: Probe, app: PitwallApp, run: int, stop_at: datetime) -> str | None:
    """Sample the live screen until the run is over or `stop_at` passes (then return None)."""
    previous: str | None = None
    recorded_at: datetime | None = None
    span_s = max(0.0, (stop_at - probe.clock()).total_seconds())
    # Loop bound: one pass per sample interval. The pass count covers the time
    # left to `stop_at`, so the loop ends even if the clock stops advancing.
    for _ in range(math.ceil(span_s / SAMPLE_INTERVAL_S) + 1):
        now = probe.clock()
        if now >= stop_at:
            return None
        if probe.ledger.full:
            return "ledger_full"
        _mark_outage(probe, run, now)
        record = sample_screen(app, run, now, previous)
        if record["changed"] or recorded_at is None or (now - recorded_at).total_seconds() >= HEARTBEAT_S:
            probe.ledger.add(record)
            recorded_at = now
        previous = record["status"]
        reason = _stop_reason(probe, app, record["status"], now)
        if reason is not None:
            return reason
        await probe.sleep(SAMPLE_INTERVAL_S)
    return None


async def run_app(probe: Probe, run: int, stop_at: datetime, stop_reason: str) -> str:
    """Run the app once on its live screen and return why the run stopped.

    The reason is "ended" (the app reported the session over), "stopped" (the
    app gave up without data), "exited", "access_denied", "ledger_full" (the
    ledger reached its cap), `stop_reason` (the clock reached `stop_at`), or
    "error" (the app raised).
    """
    probe.transport.phase = f"run-{run}"
    probe.transport.denied_since = None
    probe.ledger.add(_event(probe, "run_start", run))
    try:
        app = probe.app_factory()
        # One login and one request budget for the whole probe run, whatever the factory built.
        app.openf1_credentials = probe.credentials
        if probe.pacer is not None:
            app.openf1_pacer = probe.pacer
        async with app.run_test(size=SCREEN_SIZE) as pilot:
            await pilot.press("l")
            await pilot.pause()
            reason = await _sample_until(probe, app, run, stop_at) or stop_reason
            return_code = app.return_code
    except Exception as exc:
        # Failure mode: any error the app raises is the finding. It goes to the
        # ledger and fails the crash check; the probe keeps running.
        probe.ledger.add(_event(probe, "run_error", run, error=error_detail(exc)))
        return "error"
    probe.ledger.add(_event(probe, "run_end", run, reason=reason, return_code=return_code))
    return reason


def _last_status_is_refusal(probe: Probe) -> bool:
    """True when the app ended its run on a refusal or login-failure status, so the report already shows it."""
    samples = [record for record in probe.ledger.records if record["kind"] == "sample" and record["status"]]
    return bool(samples) and classify_status(samples[-1]["status"]) in REFUSAL_STATES


async def probe_session(probe: Probe, plan: Plan) -> None:
    """Watch for a live window, run the app in it, and keep watching while OpenF1 refuses access."""
    runs = 0
    refusal_shown = False
    rejoined = False
    probe.deadline = plan.deadline
    span_s = max(0.0, (plan.deadline - probe.clock()).total_seconds())
    # Loop bound: each pass polls once, then sleeps one watch interval or runs
    # the app. Both move the clock toward the deadline; MAX_RUNS bounds reruns.
    for _ in range(math.ceil(span_s / plan.watch_interval_s) + MAX_RUNS + 1):
        if probe.clock() >= plan.deadline or runs >= MAX_RUNS or probe.ledger.full:
            return
        outcome = await watch_once(probe)
        # A refused app is run once, so the report shows what a user sees. A
        # smoke run starts the app once whatever the answer is.
        smoke = plan.run_first and runs == 0
        if outcome == "open" or smoke or (outcome == "denied" and not refusal_shown):
            runs += 1
            refusal_shown = refusal_shown or outcome == "denied"
            rejoin_at = plan.rejoin_at if outcome == "open" and not rejoined else None
            # A rejoin time at or after the deadline never happens: the run lasts to the deadline.
            if rejoin_at is not None and probe.clock() < rejoin_at < plan.deadline:
                reason = await run_app(probe, runs, rejoin_at, "rejoin")
            else:
                reason = await run_app(probe, runs, plan.deadline, "deadline")
            if reason in ("ended", "ledger_full"):
                return
            if reason == "rejoin":
                rejoined = True
                continue
            refusal_shown = refusal_shown or reason == "access_denied" or _last_status_is_refusal(probe)
        await bounded_sleep(probe, plan.watch_interval_s)


def write_report(
    out_dir: Path,
    records: Sequence[Record],
    *,
    title: str,
    limits: Limits,
    window: Window,
    max_median_lag_s: float = DEFAULT_MAX_MEDIAN_LAG_S,
) -> Summary:
    """Derive the verdicts from the records and write summary.json and REPORT.md."""
    summary = analyze(records, limits, window[0], window[1], max_median_lag_s=max_median_lag_s)
    saved = {
        "title": title,
        "exit_code": summary.exit_code,
        "exit_meaning": EXIT_MEANINGS[summary.exit_code],
        "checks": [asdict(check) for check in summary.checks],
        "stats": summary.stats,
    }
    (out_dir / "summary.json").write_text(json.dumps(saved, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "REPORT.md").write_text(render_markdown(summary, title), encoding="utf-8")
    return summary


def utc_time(text: str) -> datetime:
    """Read an ISO 8601 time with a UTC offset; argparse reports anything else as a usage error."""
    try:
        moment = datetime.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not an ISO 8601 time: {text}") from exc  # noqa: TRY003 - argparse prints it
    if moment.tzinfo is None:
        raise argparse.ArgumentTypeError(f"the time needs a UTC offset: {text}")  # noqa: TRY003 - argparse prints it
    return moment.astimezone(UTC)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse the command line; an unusable argument exits with code 2."""
    parser = argparse.ArgumentParser(
        prog="live_probe.py",
        description="Run Pitwall headlessly through a live OpenF1 session and report checklist verdicts.",
        epilog=(
            "exit codes: 0 validated, 1 check failed, 2 usage, 3 not validated, "
            "4 access refused, 5 unreachable, 70 internal error"
        ),
    )
    parser.add_argument("--analyze", metavar="DIR", type=Path, help="re-derive the report from DIR/ledger.jsonl")
    parser.add_argument("--out-dir", metavar="DIR", type=Path, default=DEFAULT_OUT_DIR, help="parent of run folders")
    parser.add_argument("--tier", choices=sorted(TIERS), help="OpenF1 rate-limit tier for the cadence checks")
    parser.add_argument("--expect-session", metavar="KEY", type=int, help="session key the schedule expects")
    parser.add_argument("--expect-name", metavar="NAME", help="session name for the report title")
    parser.add_argument("--expect-start", metavar="ISO", type=utc_time, help="scheduled session start")
    parser.add_argument("--expect-end", metavar="ISO", type=utc_time, help="scheduled session end")
    parser.add_argument("--max-duration", metavar="S", type=float, default=DEFAULT_MAX_DURATION_S, help="hard cap")
    parser.add_argument("--watch-interval", metavar="S", type=float, default=WATCH_INTERVAL_S, help="discovery poll")
    parser.add_argument("--rejoin-at", metavar="ISO", type=utc_time, help="restart the app at this time")
    parser.add_argument("--outage-at", metavar="ISO", type=utc_time, help="start of the injected outage")
    parser.add_argument("--outage-for", metavar="S", type=float, help="length of the injected outage")
    parser.add_argument("--max-median-lag", metavar="S", type=float, help="data-lag limit during the session")
    parser.add_argument("--run-now", action="store_true", help="smoke run: start the app once with no open window")
    args = parser.parse_args(argv)
    if (args.outage_at is None) != (args.outage_for is None):
        parser.error("--outage-at and --outage-for go together")
    # A comparison with NaN is always false, so each range test is written to reject it.
    if not 0 < args.max_duration <= MAX_DURATION_S:
        parser.error(f"--max-duration must be above 0 and at most {MAX_DURATION_S:g}")
    if not MIN_WATCH_INTERVAL_S <= args.watch_interval <= MAX_WATCH_INTERVAL_S:
        parser.error(f"--watch-interval must be from {MIN_WATCH_INTERVAL_S:g} to {MAX_WATCH_INTERVAL_S:g}")
    if args.outage_for is not None and not 0 < args.outage_for < math.inf:
        parser.error("--outage-for must be a finite number above 0")
    if args.max_median_lag is not None and not math.isfinite(args.max_median_lag):
        parser.error("--max-median-lag must be a finite number")
    return args


def build_plan(args: argparse.Namespace, now: datetime) -> Plan:
    """Turn the arguments into a deadline: the session end plus the app's overrun grace, inside the hard cap."""
    limit = now + timedelta(seconds=args.max_duration)
    wanted = limit
    if args.expect_end is not None:
        # The app polls for LIVE_OVERRUN_GRACE_S after the scheduled end before
        # it reports the session ended; the margin lets the probe see that status.
        wanted = args.expect_end + timedelta(seconds=LIVE_OVERRUN_GRACE_S + END_MARGIN_S)
    return Plan(
        deadline=min(wanted, limit),
        watch_interval_s=args.watch_interval,
        rejoin_at=args.rejoin_at,
        run_first=args.run_now,
    )


def _settings(args: argparse.Namespace) -> dict[str, Any]:
    """The arguments a later --analyze needs to rebuild the same report."""
    return {
        "session": args.expect_session,
        "name": args.expect_name,
        "start": args.expect_start.isoformat() if args.expect_start else None,
        "end": args.expect_end.isoformat() if args.expect_end else None,
        "tier": args.tier,
        "max_median_lag_s": args.max_median_lag,
        "outage_at": args.outage_at.isoformat() if args.outage_at else None,
        "outage_for": args.outage_for,
        "rejoin_at": args.rejoin_at.isoformat() if args.rejoin_at else None,
    }


def _session_time(text: object) -> datetime | None:
    """Read a session time from the settings or from OpenF1; an unusable value gives None."""
    if not isinstance(text, str):
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        # Failure mode: OpenF1 sent a time the report cannot read. The window is
        # then unknown, and each check that needs it says "not observed".
        return None
    # OpenF1 times are UTC. A time without an offset gets one, so it compares with the sample times.
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _finish(out_dir: Path, records: Sequence[Record], settings: dict[str, Any]) -> int:
    """Write the report for the records and print where it is."""
    saved = next((r.get("settings", {}) for r in records if r.get("name") == "probe_start"), {})
    merged = {**saved, **{key: value for key, value in settings.items() if value is not None}}
    meta = next((r["session"] for r in reversed(records) if r.get("kind") == "http" and r.get("session")), {})
    key = merged.get("session") or meta.get("session_key")
    name = merged.get("name") or meta.get("session_name") or "session"
    start = merged.get("start") or meta.get("date_start")
    end = merged.get("end") or meta.get("date_end")
    summary = write_report(
        out_dir,
        records,
        title=f"{name} ({key})" if key else "no session found",
        limits=TIERS[merged.get("tier") or "free"],
        window=(_session_time(start), _session_time(end)),
        max_median_lag_s=merged.get("max_median_lag_s") or DEFAULT_MAX_MEDIAN_LAG_S,
    )
    print(json.dumps({"exit_code": summary.exit_code, "report": str(out_dir / "REPORT.md")}))
    return summary.exit_code


def run_git(args: Sequence[str]) -> str:
    """Run git in the repository that holds this script and return its output; failures raise."""
    command = ["git", *args]
    done = subprocess.run(  # noqa: S603 - a fixed argument list, no shell, no user input
        command,
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT_S,
        check=True,
        cwd=Path(__file__).resolve().parent,
    )
    return done.stdout


def read_build(runner: Callable[[Sequence[str]], str] = run_git) -> dict[str, Any]:
    """Name the code under test: package version, full commit, and whether tracked files changed.

    A missing git, a timeout, or a git error gives null for the field it blocks.
    """
    build: dict[str, Any] = {"version": pitwall.__version__, "commit": None, "dirty": None}
    try:
        build["commit"] = runner(["rev-parse", "HEAD"]).strip() or None
    except (OSError, subprocess.SubprocessError):
        # Git is missing, slow, or failing. The report shows an unknown commit.
        build["commit"] = None
    try:
        build["dirty"] = bool(runner(["status", "--porcelain", "--untracked-files=no"]).strip())
    except (OSError, subprocess.SubprocessError):
        # Same containment: the report shows an unknown tree state.
        build["dirty"] = None
    return build


def probe_start_record(args: argparse.Namespace, started: datetime, build: dict[str, Any]) -> Record:
    """The first ledger event: what the probe was asked to do and which build ran it."""
    return {
        "kind": "event",
        "ts": started.isoformat(),
        "name": "probe_start",
        "run": 0,
        "settings": _settings(args),
        "build": build,
    }


def backstop_limit_s(deadline: datetime, now: datetime) -> float:
    """Seconds the probe may run: the time to its deadline plus a grace for the last run to close."""
    return max(0.0, (deadline - now).total_seconds()) + BACKSTOP_GRACE_S


async def run_with_backstop(work: Awaitable[object], limit_s: float, on_timeout: Callable[[], None]) -> None:
    """Await `work` for at most `limit_s` seconds; on a timeout call `on_timeout` and return.

    A TimeoutError the work raises itself is not a backstop timeout and passes through.
    """
    backstop = asyncio.timeout(limit_s)
    try:
        async with backstop:
            await work
    except TimeoutError:
        if not backstop.expired():
            raise
        on_timeout()


class SignalLoop(Protocol):
    def add_signal_handler(self, sig: int, callback: Callable[[], object]) -> None: ...


class Cancellable(Protocol):
    def cancel(self) -> object: ...


def install_stop_handlers(loop: SignalLoop, task: Cancellable) -> None:
    """Cancel `task` on the first SIGINT or SIGTERM, then ignore both signals.

    After the first signal the cleanup and the report must finish, so a second
    signal does nothing.
    """
    stopped = False

    def ignore() -> None:
        """Do nothing: the probe is already stopping."""

    def stop() -> None:
        nonlocal stopped
        if stopped:
            return
        stopped = True
        task.cancel()
        for number in STOP_SIGNALS:
            loop.add_signal_handler(number, ignore)

    for number in STOP_SIGNALS:
        loop.add_signal_handler(number, stop)


def _utc_now() -> datetime:
    return datetime.now(UTC)


class Watchdog(Protocol):
    daemon: bool

    def start(self) -> None: ...

    def cancel(self) -> None: ...


def arm_watchdog(
    limit_s: float,
    *,
    timer: Callable[..., Watchdog] = threading.Timer,
    kill: Callable[[int], object] = os._exit,
) -> Watchdog:
    """Start a daemon timer that ends the process with EXIT_INTERNAL after `limit_s` seconds.

    Last resort for an app that never stops after the backstop cancel. Without
    it the process lives on, and under the scheduler `caffeinate` keeps the Mac awake.
    """

    def fire() -> None:
        print(f"live_probe: watchdog expired after {limit_s:g} s; the probe is stuck and ends now", file=sys.stderr)
        kill(EXIT_INTERNAL)

    watchdog = timer(limit_s, fire)
    watchdog.daemon = True
    watchdog.start()
    return watchdog


async def _close_transport(inner: httpx.AsyncBaseTransport, task: asyncio.Task[Any]) -> None:
    """Close the transport. A signal during the close must not cost the report."""
    try:
        await inner.aclose()
    except asyncio.CancelledError:
        # Failure mode: the first stop signal arrived while the close ran. The
        # close is over either way, so clear the cancel and go on to the report.
        task.uncancel()


async def _session_part(probe: Probe, plan: Plan, task: asyncio.Task[Any]) -> None:
    """Run the session under the backstop; a signal or a probe defect still leaves its ledger event."""
    ledger = probe.ledger

    def record_timeout() -> None:
        ledger.add({"kind": "event", "ts": _utc_now().isoformat(), "name": "probe_timeout", "run": 0})

    try:
        # Backstop: a hang in the app or the network must not hold the report back.
        await run_with_backstop(probe_session(probe, plan), backstop_limit_s(plan.deadline, _utc_now()), record_timeout)
    except asyncio.CancelledError:
        # A signal stopped the probe (logout, shutdown, Ctrl-C). The evidence
        # recorded so far still gets its report.
        task.uncancel()
        ledger.add({"kind": "event", "ts": _utc_now().isoformat(), "name": "probe_interrupted", "run": 0})
    except Exception as exc:
        # Failure mode: a defect in the probe. The run cannot be trusted, so the
        # ledger says so (exit code 70) and the report still gets written.
        traceback.print_exc()
        ledger.add(
            {"kind": "event", "ts": _utc_now().isoformat(), "name": "probe_error", "run": 0, "error": error_detail(exc)}
        )


async def _run(args: argparse.Namespace, credentials: OpenF1Credentials | None = None) -> int:
    """Probe one session against the real OpenF1 API and write its report."""
    task = asyncio.current_task()
    if task is None:
        raise RuntimeError("the probe must run inside an asyncio task")  # noqa: TRY003 - invariant of asyncio.run
    # First act: a signal during the set-up below must reach the report path.
    install_stop_handlers(asyncio.get_running_loop(), task)
    started = _utc_now()
    suffix = f"-{args.expect_session}" if args.expect_session else ""
    out_dir = args.out_dir / f"{started:%Y%m%dT%H%M%SZ}{suffix}"
    out_dir.mkdir(parents=True)
    ledger = Ledger(out_dir / "ledger.jsonl")
    ledger.add(probe_start_record(args, started, read_build()))
    outage = None
    if args.outage_at is not None:
        outage = Outage(args.outage_at, args.outage_at + timedelta(seconds=args.outage_for))
    inner = httpx.AsyncHTTPTransport()
    transport = RecordingTransport(inner, ledger, _utc_now, outage=outage)
    factory = make_app_factory(transport, db_path=str(out_dir / "pitwall.db"))
    probe = Probe(
        ledger=ledger,
        transport=transport,
        clock=_utc_now,
        sleep=asyncio.sleep,
        app_factory=factory,
        credentials=credentials,
    )
    plan = build_plan(args, started)
    watchdog = arm_watchdog(backstop_limit_s(plan.deadline, _utc_now()) + WATCHDOG_GRACE_S)
    try:
        await _session_part(probe, plan, task)
    finally:
        await _close_transport(inner, task)
        watchdog.cancel()
    return _finish(out_dir, ledger.records, _settings(args))


def _dispatch(args: argparse.Namespace, environ: Mapping[str, str] | None = None) -> int:
    if args.analyze is None:
        # The login comes from the environment only. This is the one place in the scripts that reads it.
        try:
            credentials = credentials_from_env(os.environ if environ is None else environ)
        except CredentialsError as exc:
            print(f"live_probe: {exc}", file=sys.stderr)
            return EXIT_USAGE
        return asyncio.run(_run(args, credentials))
    try:
        records = read_ledger(args.analyze / "ledger.jsonl")
    except (OSError, ValueError) as exc:
        print(f"live_probe: cannot read the ledger: {exc}", file=sys.stderr)
        return EXIT_USAGE
    return _finish(args.analyze, records, _settings(args))


def main(argv: Sequence[str] | None = None, environ: Mapping[str, str] | None = None) -> int:
    """Run the probe, or rebuild a report from a saved ledger with --analyze.

    A bad argument exits with code 2 through argparse. Any other unexpected
    error prints its traceback on stderr and returns EXIT_INTERNAL, so a crash
    never shows as Python's default exit code 1 (a failed check).
    """
    try:
        return _dispatch(parse_args(argv), environ)
    except Exception:
        traceback.print_exc()
        return EXIT_INTERNAL


if __name__ == "__main__":
    sys.exit(main())
