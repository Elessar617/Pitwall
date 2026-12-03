"""Behavior tests for the launchd scheduler of the live probe: the plan, the property list, OpenF1, the Mac."""

import os
import plistlib
import re
import subprocess
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import live_probe
import pytest
import schedule_live_probe as slp

from pitwall.openf1.models import Session

NEW_YORK = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 3, 4, 0, tzinfo=UTC)
PREFIX = "dev.pitwall.live-probe"
FP1_LABEL = f"{PREFIX}.11429"
RACE_LABEL = f"{PREFIX}.11436"
SESSION_ROW = {
    "session_key": 11429,
    "meeting_key": 1302,
    "session_name": "Practice 1",
    "date_start": "2026-12-04T09:30:00+00:00",
    "date_end": "2026-12-04T10:30:00+00:00",
    "is_cancelled": False,
}


def session(key: int, name: str, start: datetime, hours: float = 1.0, meeting: int = 1302) -> Session:
    return Session(
        session_key=key,
        meeting_key=meeting,
        session_name=name,
        date_start=start,
        date_end=start + timedelta(hours=hours),
    )


FP1 = session(11429, "Practice 1", datetime(2026, 12, 4, 9, 30, tzinfo=UTC))
RACE = session(11436, "Race", datetime(2026, 12, 6, 13, 0, tzinfo=UTC), hours=2.0)
LUSAIL_RACE = session(11428, "Race", datetime(2026, 11, 29, 16, 0, tzinfo=UTC), hours=2.0, meeting=1301)


HOST = slp.Host(repo=Path("/checkout"), agents_dir=Path("/agents"), uid=501)


# --- planning: which jobs, when ---------------------------------------------


def test_session_job_starts_twenty_minutes_before_the_session() -> None:
    job = slp.session_job(FP1, "free")

    assert job.label == FP1_LABEL
    assert job.title == "Practice 1"
    assert job.fire_at == datetime(2026, 12, 4, 9, 10, tzinfo=UTC)


def test_session_job_expires_when_the_app_stops_polling() -> None:
    job = slp.session_job(FP1, "free")

    assert job.not_after == datetime(2026, 12, 4, 11, 30, tzinfo=UTC)


def test_session_job_gives_the_probe_the_schedule_and_both_drills() -> None:
    args = live_probe.parse_args(slp.session_job(FP1, "sponsor").probe_args)

    assert (args.expect_session, args.expect_name, args.tier) == (11429, "Practice 1", "sponsor")
    assert (args.expect_start, args.expect_end) == (FP1.date_start, FP1.date_end)
    assert (args.outage_at, args.outage_for) == (datetime(2026, 12, 4, 9, 40, tzinfo=UTC), 45.0)
    assert args.rejoin_at == datetime(2026, 12, 4, 9, 55, tzinfo=UTC)


def test_session_name_that_starts_with_a_dash_stays_a_value() -> None:
    odd = session(1, "--analyze", NOW)

    args = live_probe.parse_args(slp.session_job(odd, "free").probe_args)

    assert args.expect_name == "--analyze"
    assert args.analyze is None


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("Race\u0001", "Race"),
        ("Race\ud800", "Race"),
        ("Sprint\nShootout", "Sprint Shootout"),
        ("  Sprint \t\t Shootout  ", "Sprint Shootout"),
        ("Pra\u00a0ctice", "Pra ctice"),
        ("a" * 59 + " b", "a" * 59),
        ("\u0001\ud800", "session"),
        ("   ", "session"),
        ("", "session"),
    ],
)
def test_session_job_cleans_an_untrusted_session_name(raw: str, clean: str) -> None:
    job = slp.session_job(session(1, raw, NOW), "free")

    assert job.title == clean
    assert f"--expect-name={clean}" in job.probe_args


def test_session_job_caps_a_long_session_name_at_sixty_characters() -> None:
    job = slp.session_job(session(1, "R" * 500, NOW), "free")

    assert job.title == "R" * 60


@pytest.mark.parametrize("raw", ["Race\u0001", "Race\ud800", "Sprint\nShootout", "R" * 500, "\u0001\ud800"])
def test_session_job_gives_a_property_list_that_launchd_can_store(raw: str) -> None:
    job = slp.session_job(session(1, raw, NOW), "free")

    stored = plistlib.loads(plistlib.dumps(slp.build_plist(job, HOST, NEW_YORK)))

    assert stored["Label"] == job.label


def test_plan_jobs_keeps_the_sessions_in_the_window_in_start_order() -> None:
    jobs = slp.plan_jobs([RACE, LUSAIL_RACE, FP1], NOW, days=7, tier="free")

    assert [job.label for job in jobs] == [FP1_LABEL, RACE_LABEL]


def test_plan_jobs_drops_a_session_that_starts_after_the_window() -> None:
    jobs = slp.plan_jobs([FP1, RACE], NOW, days=2, tier="free")

    assert [job.title for job in jobs] == ["Practice 1"]


def test_plan_jobs_drops_a_session_the_app_no_longer_polls() -> None:
    after_grace = FP1.date_end + timedelta(hours=1)

    assert slp.plan_jobs([FP1], after_grace, days=7, tier="free") == []


def test_plan_jobs_keeps_a_session_the_app_still_polls() -> None:
    inside_grace = FP1.date_end + timedelta(minutes=58)

    assert [job.label for job in slp.plan_jobs([FP1], inside_grace, days=7, tier="free")] == [FP1_LABEL]


@pytest.mark.parametrize("late", [timedelta(minutes=59), timedelta(minutes=59, seconds=30)])
def test_plan_jobs_drops_a_session_whose_job_would_fire_after_its_own_expiry(late: timedelta) -> None:
    assert slp.plan_jobs([FP1], FP1.date_end + late, days=7, tier="free") == []


LONGEST_S = 12 * 3600


def test_the_longest_plausible_session_is_twelve_hours() -> None:
    assert slp.MAX_SESSION_S == LONGEST_S


def session_lasting(seconds: float, key: int = 5) -> Session:
    start = datetime(2026, 12, 4, 9, 30, tzinfo=UTC)
    return Session(
        session_key=key,
        meeting_key=1302,
        session_name="Odd",
        date_start=start,
        date_end=start + timedelta(seconds=seconds),
    )


@pytest.mark.parametrize("seconds", [0, -3600, LONGEST_S + 1])
def test_plan_jobs_skips_a_session_with_implausible_times(seconds: float) -> None:
    assert slp.plan_jobs([session_lasting(seconds)], NOW, days=7, tier="free") == []


def test_plan_jobs_keeps_a_session_of_exactly_the_longest_plausible_length() -> None:
    jobs = slp.plan_jobs([session_lasting(LONGEST_S)], NOW, days=7, tier="free")

    assert [job.label for job in jobs] == [f"{PREFIX}.5"]


def test_implausible_sessions_names_each_one_that_starts_in_the_window() -> None:
    odd = [session_lasting(0, key=5), session_lasting(-60, key=6), session_lasting(3600, key=7)]
    far = Session(
        session_key=8,
        meeting_key=1,
        session_name="Far",
        date_start=NOW + timedelta(days=30),
        date_end=NOW + timedelta(days=30),
    )

    found = slp.implausible_sessions([*odd, far, FP1], NOW, days=7)

    assert [item.session_key for item in found] == [5, 6]


def test_plan_jobs_starts_a_session_that_is_already_live_at_the_next_whole_minute() -> None:
    during = FP1.date_start + timedelta(minutes=5, seconds=30)

    (job,) = slp.plan_jobs([FP1], during, days=7, tier="free")

    assert job.fire_at == datetime(2026, 12, 4, 9, 37, tzinfo=UTC)


def test_plan_jobs_leaves_at_least_one_minute_before_a_late_start() -> None:
    during = FP1.date_start + timedelta(minutes=5)

    (job,) = slp.plan_jobs([FP1], during, days=7, tier="free")

    assert job.fire_at == datetime(2026, 12, 4, 9, 36, tzinfo=UTC)


def test_calendar_interval_is_the_local_wall_clock_time() -> None:
    fire_at = datetime(2026, 12, 4, 9, 10, tzinfo=UTC)

    assert slp.calendar_interval(fire_at, NEW_YORK) == {"Month": 12, "Day": 4, "Hour": 4, "Minute": 10}


def test_calendar_interval_moves_to_the_local_date() -> None:
    fire_at = datetime(2026, 12, 4, 2, 10, tzinfo=UTC)

    assert slp.calendar_interval(fire_at, NEW_YORK) == {"Month": 12, "Day": 3, "Hour": 21, "Minute": 10}


# --- the property list launchd reads ------------------------------------------


def test_plist_starts_the_wrapper_with_the_checkout_python() -> None:
    job = slp.session_job(FP1, "free")

    program = slp.build_plist(job, HOST, NEW_YORK)["ProgramArguments"]

    assert program[:6] == [
        str(HOST.python),
        str(HOST.script),
        "run-job",
        FP1_LABEL,
        "--not-after=2026-12-04T11:30:00+00:00",
        "--",
    ]
    assert tuple(program[6:]) == job.probe_args


def test_plist_runs_once_in_the_checkout_and_logs_there() -> None:
    plist = slp.build_plist(slp.session_job(FP1, "free"), HOST, NEW_YORK)

    logs = HOST.repo / "data" / "live-validation" / "logs"
    assert plist["Label"] == FP1_LABEL
    assert plist["StartCalendarInterval"] == {"Month": 12, "Day": 4, "Hour": 4, "Minute": 10}
    assert plist["WorkingDirectory"] == str(HOST.repo)
    assert plist["StandardOutPath"] == str(logs / f"{FP1_LABEL}.out.log")
    assert plist["StandardErrorPath"] == str(logs / f"{FP1_LABEL}.err.log")
    assert (plist["KeepAlive"], plist["LaunchOnlyOnce"]) == (False, True)


def test_plist_command_is_one_the_scheduler_accepts() -> None:
    job = slp.session_job(FP1, "free")
    program = slp.build_plist(job, HOST, NEW_YORK)["ProgramArguments"]

    args = slp.parse_args(program[2:])

    assert (args.command, args.label, args.not_after) == ("run-job", FP1_LABEL, job.not_after)
    assert tuple(args.probe_args) == job.probe_args


# --- reading the season from OpenF1 ---------------------------------------------


def answering(status: int, **body: Any) -> httpx.MockTransport:
    return httpx.MockTransport(lambda request: httpx.Response(status, **body))


def test_fetch_sessions_asks_openf1_for_one_season() -> None:
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, json=[SESSION_ROW])

    sessions = slp.fetch_sessions(2026, httpx.MockTransport(handler))

    assert sessions == [FP1]
    assert [(url.host, url.path, url.query) for url in seen] == [("api.openf1.org", "/v1/sessions", b"year=2026")]


def test_fetch_sessions_drops_a_cancelled_session() -> None:
    cancelled = {**SESSION_ROW, "session_key": 11430, "is_cancelled": True}

    sessions = slp.fetch_sessions(2026, answering(200, json=[SESSION_ROW, cancelled]))

    assert [found.session_key for found in sessions] == [11429]


def test_fetch_sessions_reads_not_found_as_an_empty_season() -> None:
    assert slp.fetch_sessions(2031, answering(404, json={"detail": "No results found."})) == []


def test_fetch_sessions_says_why_openf1_refuses_during_a_live_session() -> None:
    with pytest.raises(slp.FetchError, match=r"HTTP 401.*while a session is live"):
        slp.fetch_sessions(2026, answering(401, json={"detail": "Unauthorized"}))


def test_fetch_sessions_names_another_failed_status() -> None:
    with pytest.raises(slp.FetchError, match=r"HTTP 503$"):
        slp.fetch_sessions(2026, answering(503))


def test_fetch_sessions_reports_a_network_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(slp.FetchError, match="cannot reach OpenF1"):
        slp.fetch_sessions(2026, httpx.MockTransport(handler))


def test_fetch_sessions_reports_a_session_list_with_a_missing_field() -> None:
    with pytest.raises(slp.FetchError, match="unusable session list"):
        slp.fetch_sessions(2026, answering(200, json=[{"session_key": 1}]))


def test_fetch_sessions_reports_a_body_that_is_not_json() -> None:
    with pytest.raises(slp.FetchError, match="unusable session list"):
        slp.fetch_sessions(2026, answering(200, text="<html>"))


def test_fetch_sessions_rejects_a_body_over_the_size_limit() -> None:
    body = b"[" + b" " * slp.MAX_BODY_BYTES + b"]"

    with pytest.raises(slp.FetchError, match="too large"):
        slp.fetch_sessions(2026, answering(200, content=body))


def test_fetch_sessions_accepts_a_body_of_exactly_the_size_limit() -> None:
    body = b"[]" + b" " * (slp.MAX_BODY_BYTES - 2)

    assert slp.fetch_sessions(2026, answering(200, content=body)) == []


# --- the command line and the real Mac -----------------------------------------


def test_a_system_without_launchd_is_a_usage_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(slp.sys, "platform", "linux")

    code = slp.main(["status"])

    assert code == 2
    assert "macOS" in capsys.readouterr().err


def test_real_env_points_at_this_checkout_and_the_user_launch_agents() -> None:
    env = slp.real_env()

    assert env.host.repo == Path(slp.__file__).resolve().parents[1]
    assert env.host.agents_dir == Path.home() / "Library" / "LaunchAgents"
    assert env.host.uid == os.getuid()
    assert env.probe_main is live_probe.main


def test_launchctl_runner_returns_the_exit_code_and_the_output(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(slp, "LAUNCHCTL", sys.executable)

    done = slp.run_launchctl(["-c", "import sys; print('held'); sys.exit(113)"])

    assert (done.returncode, done.stdout) == (113, "held\n")


def test_launchctl_runner_reports_a_program_it_cannot_start(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(slp, "LAUNCHCTL", str(tmp_path / "missing"))

    with pytest.raises(slp.LaunchdError, match="cannot run launchctl"):
        slp.run_launchctl(["print", "gui/501/x"])


class FakeKeeper:
    """Stands in for the caffeinate process."""

    def __init__(self, events: list[Any], stuck_waits: int = 0) -> None:
        self.events = events
        # How many wait calls raise TimeoutExpired before one succeeds.
        self.stuck_waits = stuck_waits

    def terminate(self) -> None:
        self.events.append("terminate")

    def kill(self) -> None:
        self.events.append("kill")

    def wait(self, timeout: float) -> int:
        self.events.append("wait")
        if self.stuck_waits > 0:
            self.stuck_waits -= 1
            raise subprocess.TimeoutExpired("caffeinate", timeout)
        return 0


def test_caffeinate_watches_this_process_and_stops_when_the_block_ends() -> None:
    events: list[Any] = []

    def popen(argv: Sequence[str], **options: Any) -> FakeKeeper:
        events.append(tuple(argv))
        return FakeKeeper(events)

    with slp.caffeinate(popen):
        events.append("inside")

    assert events == [(slp.CAFFEINATE, "-is", "-w", str(os.getpid())), "inside", "terminate", "wait"]


def test_caffeinate_stops_the_keeper_when_the_block_raises() -> None:
    events: list[Any] = []

    with pytest.raises(RuntimeError), slp.caffeinate(lambda argv, **options: FakeKeeper(events)):
        raise RuntimeError

    assert events == ["terminate", "wait"]


def test_caffeinate_kills_a_keeper_that_ignores_the_terminate_and_waits_again() -> None:
    events: list[Any] = []

    with slp.caffeinate(lambda argv, **options: FakeKeeper(events, stuck_waits=1)):
        pass

    assert events == ["terminate", "wait", "kill", "wait"]


def test_caffeinate_keeps_the_exception_of_the_block_when_the_clean_up_fails(
    capsys: pytest.CaptureFixture[str],
) -> None:
    events: list[Any] = []

    with (
        pytest.raises(RuntimeError, match="body"),
        slp.caffeinate(lambda argv, **options: FakeKeeper(events, stuck_waits=2)),
    ):
        raise RuntimeError("body")

    assert events == ["terminate", "wait", "kill", "wait"]
    assert "caffeinate" in capsys.readouterr().err


def returns_from_the_block(keeper: FakeKeeper) -> int:
    with slp.caffeinate(lambda argv, **options: keeper):
        return 7
    return 0  # pragma: no cover - the return above leaves the function


def test_caffeinate_keeps_the_return_value_of_the_block_when_the_clean_up_fails() -> None:
    assert returns_from_the_block(FakeKeeper([], stuck_waits=2)) == 7


# --- the exit codes ---------------------------------------------------------------


def exit_codes() -> dict[str, int]:
    return {name: value for name, value in vars(slp).items() if name.startswith("EXIT_") and isinstance(value, int)}


def test_the_module_docstring_lists_every_exit_code() -> None:
    doc = slp.__doc__ or ""

    missing = [name for name, code in exit_codes().items() if re.search(rf"^\s+{code}\s", doc, re.MULTILINE) is None]

    assert missing == []
    assert slp.EXIT_INTERNAL == 70


def test_the_help_epilog_lists_every_exit_code(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        slp.parse_args(["--help"])

    epilog = " ".join(capsys.readouterr().out.split()).partition("exit codes:")[2]
    missing = [name for name, code in exit_codes().items() if f"{code} " not in epilog]
    assert missing == []
