"""Behavior tests for how the probe runs: deadlines, signals, crashes, exit codes, and the start record."""

import asyncio
import signal
import subprocess
import threading
from collections.abc import Callable, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import httpx
import live_probe
import pytest
from live_probe import (
    SAMPLE_INTERVAL_S,
    Plan,
    install_stop_handlers,
    main,
    parse_args,
    probe_session,
    probe_start_record,
    read_build,
    run_with_backstop,
    sample_screen,
)
from test_live_probe import (  # noqa: F401 - build_probe is a pytest fixture shared from the sibling module
    IN_SESSION,
    build_probe,
    of_kind,
    openf1_handler,
    session_at,
)
from textual.app import ScreenStackError

import pitwall
from pitwall.app import PitwallApp

SHA = "0123456789abcdef0123456789abcdef01234567"


class FakePilot:
    async def press(self, *keys: str) -> None:
        """Accept the key the probe presses and do nothing."""

    async def pause(self) -> None:
        """Accept the pause the probe requests and return at once."""


class FakeApp:
    """A stand-in for the Textual app: it has no screen and reports a fixed return code."""

    def __init__(self, return_code: int | None = None) -> None:
        self.return_code = return_code

    @property
    def screen(self) -> Any:
        raise ScreenStackError("no screen on the stack")  # noqa: TRY003 - the Textual error under test

    @asynccontextmanager
    async def run_test(self, *, size: tuple[int, int]):
        yield FakePilot()


def fake_app_factory(return_code: int | None = None) -> Callable[[], PitwallApp]:
    return lambda: cast("PitwallApp", FakeApp(return_code))


def plan_args(*argv: str):
    return parse_args(list(argv))


# --- P1: the probe never outlives its deadline ---------------------------------------


def stale_session(fake):
    stale = session_at(IN_SESSION - timedelta(days=5), IN_SESSION - timedelta(days=4))
    return lambda request: httpx.Response(200, json=stale)


def refuse_every_request(fake):
    return lambda request: httpx.Response(401, json={"detail": "Live session in progress"})


def rate_limit_every_request(fake):
    return lambda request: httpx.Response(429, json={"detail": "Too many requests"})


def broken_factory():
    raise RuntimeError("boom")


@pytest.mark.parametrize(
    ("handler", "factory", "seconds"),
    [
        pytest.param(stale_session, None, 100, id="session-already-ended"),
        pytest.param(refuse_every_request, None, 100, id="openf1-refuses-everything"),
        # The watch client backs off 1, 2, and 4 s on HTTP 429; the second poll starts 1 s before the deadline.
        pytest.param(rate_limit_every_request, None, 68, id="openf1-rate-limits-everything"),
        pytest.param(
            lambda fake: openf1_handler(Path("unused"), fake), broken_factory, 100, id="app-crashes-every-run"
        ),
    ],
)
async def test_probe_session_returns_by_the_deadline(build_probe, handler, factory, seconds):  # noqa: F811 - pytest fixture shared from the sibling module
    deadline = IN_SESSION + timedelta(seconds=seconds)
    if factory is None:
        probe = build_probe(handler, IN_SESSION)
    else:
        probe = build_probe(handler, IN_SESSION, app_factory=factory)

    await probe_session(probe, Plan(deadline=deadline))

    assert probe.clock() <= deadline + timedelta(seconds=SAMPLE_INTERVAL_S)


async def test_probe_session_ends_a_run_at_the_deadline_when_the_rejoin_time_is_later(build_probe, excerpt_dir):  # noqa: F811 - pytest fixture shared from the sibling module
    deadline = IN_SESSION + timedelta(seconds=100)
    probe = build_probe(lambda fake: openf1_handler(excerpt_dir, fake), IN_SESSION)

    await probe_session(probe, Plan(deadline=deadline, rejoin_at=IN_SESSION + timedelta(seconds=400)))

    events = [(e["name"], e.get("reason")) for e in of_kind(probe, "event")]
    assert events == [("run_start", None), ("run_end", "deadline")]
    assert probe.clock() <= deadline + timedelta(seconds=SAMPLE_INTERVAL_S)


# --- P8: the probe stops when the ledger is full ----------------------------------------


async def test_probe_stops_the_run_and_returns_when_the_ledger_is_full(build_probe, excerpt_dir):  # noqa: F811 - pytest fixture shared from the sibling module
    probe = build_probe(lambda fake: openf1_handler(excerpt_dir, fake), IN_SESSION)
    probe.ledger.limit = 12
    deadline = IN_SESSION + timedelta(hours=1)

    await probe_session(probe, Plan(deadline=deadline))

    assert probe.ledger.full is True
    assert probe.ledger.records[-1]["name"] == "ledger_full"
    assert len(probe.ledger.records) == 13
    assert probe.clock() < deadline - timedelta(minutes=30)


# --- P3: the backstop ---------------------------------------------------------------------


async def test_backstop_calls_the_timeout_handler_when_the_work_never_finishes():
    timed_out: list[bool] = []

    await run_with_backstop(asyncio.Event().wait(), 0.01, lambda: timed_out.append(True))

    assert timed_out == [True]


async def test_backstop_leaves_finished_work_alone():
    timed_out: list[bool] = []
    done: list[bool] = []

    async def work() -> None:
        done.append(True)

    await run_with_backstop(work(), 5.0, lambda: timed_out.append(True))

    assert done == [True]
    assert timed_out == []


async def test_backstop_does_not_hide_a_timeout_error_raised_by_the_work():
    async def work() -> None:
        raise TimeoutError("the work's own error")  # noqa: TRY003 - the error under test

    with pytest.raises(TimeoutError, match="the work's own error"):
        await run_with_backstop(work(), 5.0, lambda: None)


def test_backstop_limit_is_the_time_to_the_deadline_plus_the_grace():
    deadline = IN_SESSION + timedelta(seconds=500)

    assert live_probe.backstop_limit_s(deadline, IN_SESSION) == 500 + live_probe.BACKSTOP_GRACE_S
    assert live_probe.backstop_limit_s(deadline, deadline + timedelta(hours=1)) == live_probe.BACKSTOP_GRACE_S
    assert live_probe.BACKSTOP_GRACE_S == 120.0


async def test_run_records_a_probe_timeout_and_still_writes_the_report(tmp_path, monkeypatch, capsys):
    async def hang(probe, plan):
        await asyncio.Event().wait()

    monkeypatch.setattr(live_probe, "probe_session", hang)
    monkeypatch.setattr(live_probe, "install_stop_handlers", lambda loop, task: None)
    monkeypatch.setattr(live_probe, "read_build", lambda: {"version": "t", "commit": None, "dirty": None})
    monkeypatch.setattr(live_probe, "BACKSTOP_GRACE_S", -10_000.0)
    # The negative grace would give the real watchdog a negative interval: it would end the test process.
    monkeypatch.setattr(live_probe, "arm_watchdog", lambda limit_s: threading.Timer(1e9, lambda: None))
    args = plan_args("--out-dir", str(tmp_path), "--max-duration", "900")

    code = await live_probe._run(args)

    (run_dir,) = tmp_path.iterdir()
    names = [
        line for line in (run_dir / "ledger.jsonl").read_text(encoding="utf-8").splitlines() if "probe_timeout" in line
    ]
    assert len(names) == 1
    assert (run_dir / "REPORT.md").exists()
    assert code == 1
    assert '"exit_code": 1' in capsys.readouterr().out


# --- P4: signals ------------------------------------------------------------------------


class FakeLoop:
    def __init__(self) -> None:
        self.calls: list[tuple[int, Callable[[], object]]] = []

    def add_signal_handler(self, sig: int, callback: Callable[[], object]) -> None:
        self.calls.append((sig, callback))


class FakeTask:
    def __init__(self) -> None:
        self.cancels = 0

    def cancel(self) -> bool:
        self.cancels += 1
        return True


def test_first_stop_signal_cancels_the_task_once_and_later_signals_are_ignored():
    loop, task = FakeLoop(), FakeTask()

    install_stop_handlers(loop, task)

    registered = dict(loop.calls)
    assert set(registered) == {signal.SIGINT, signal.SIGTERM}
    registered[signal.SIGINT]()
    registered[signal.SIGTERM]()
    assert task.cancels == 1
    replaced = loop.calls[2:]
    assert {sig for sig, _callback in replaced} == {signal.SIGINT, signal.SIGTERM}
    for _sig, callback in replaced:
        callback()
    assert task.cancels == 1


def test_no_signal_handler_cancels_the_task_before_a_signal_arrives():
    loop, task = FakeLoop(), FakeTask()

    install_stop_handlers(loop, task)

    assert task.cancels == 0
    assert len(loop.calls) == 2


# --- P5 and P6: the screen and the return code --------------------------------------------


def test_sample_screen_reads_no_status_when_no_screen_is_on_the_stack():
    record = sample_screen(cast("PitwallApp", FakeApp()), 1, IN_SESSION, None)

    assert record["status"] is None
    assert record["changed"] is False
    assert record["table_shown"] is False


async def test_run_end_records_the_return_code_of_an_app_that_exited(build_probe, excerpt_dir):  # noqa: F811 - pytest fixture shared from the sibling module
    probe = build_probe(
        lambda fake: openf1_handler(excerpt_dir, fake), IN_SESSION, app_factory=fake_app_factory(return_code=3)
    )

    await probe_session(probe, Plan(deadline=IN_SESSION + timedelta(seconds=60)))

    run_end = next(e for e in of_kind(probe, "event") if e["name"] == "run_end")
    assert run_end["reason"] == "exited"
    assert run_end["return_code"] == 3


async def test_run_end_records_a_null_return_code_when_the_app_did_not_exit(build_probe, excerpt_dir):  # noqa: F811 - pytest fixture shared from the sibling module
    probe = build_probe(lambda fake: openf1_handler(excerpt_dir, fake), IN_SESSION, app_factory=fake_app_factory())

    await probe_session(probe, Plan(deadline=IN_SESSION + timedelta(seconds=30)))

    run_end = next(e for e in of_kind(probe, "event") if e["name"] == "run_end")
    assert run_end["reason"] == "deadline"
    assert run_end["return_code"] is None


# --- P10: the error detail ------------------------------------------------------------------


async def test_run_error_detail_has_no_control_character_or_home_path_and_stays_capped(
    build_probe,  # noqa: F811 - pytest fixture shared from the sibling module
    excerpt_dir,
    monkeypatch,
    tmp_path,
):
    home = tmp_path / "someone"
    monkeypatch.setenv("HOME", str(home))

    def failing_factory():
        raise RuntimeError(f"cannot open {home}/data/pitwall.db\n\x1b[31m{'x' * 500}")  # noqa: TRY003 - the error under test

    probe = build_probe(lambda fake: openf1_handler(excerpt_dir, fake), IN_SESSION, app_factory=failing_factory)

    await probe_session(probe, Plan(deadline=IN_SESSION + timedelta(seconds=30)))

    detail = next(e for e in of_kind(probe, "event") if e["name"] == "run_error")["error"]
    assert detail.startswith("RuntimeError: cannot open ~/data/pitwall.db  [31m")
    assert str(home) not in detail
    assert all(char.isprintable() for char in detail)
    assert len(detail) == live_probe.DETAIL_LIMIT


# --- P12: the exit code of a crash -----------------------------------------------------------


def test_main_returns_the_internal_error_code_and_prints_the_traceback_for_a_crash(monkeypatch, capsys):
    async def crash(args, credentials=None):
        raise RuntimeError("the probe broke")  # noqa: TRY003 - the error under test

    monkeypatch.setattr(live_probe, "_run", crash)

    code = main(["--max-duration", "60"])

    assert code == 70
    err = capsys.readouterr().err
    assert "Traceback" in err
    assert "RuntimeError: the probe broke" in err


def test_main_lets_an_argument_error_exit_with_code_2(capsys):
    with pytest.raises(SystemExit) as raised:
        main(["--tier", "platinum"])

    assert raised.value.code == 2
    assert capsys.readouterr().err


# --- P2: argument validation --------------------------------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        ["--watch-interval", "nan"],
        ["--watch-interval", "inf"],
        ["--watch-interval", "29.9"],
        ["--watch-interval", "600.1"],
        ["--outage-at", "2026-05-24T19:10:00+00:00", "--outage-for", "nan"],
        ["--outage-at", "2026-05-24T19:10:00+00:00", "--outage-for", "inf"],
        ["--outage-at", "2026-05-24T19:10:00+00:00", "--outage-for", "0"],
        ["--outage-at", "2026-05-24T19:10:00+00:00", "--outage-for", "-5"],
        ["--max-duration", "nan"],
        ["--max-duration", "inf"],
        ["--max-median-lag", "nan"],
        ["--max-median-lag", "inf"],
    ],
)
def test_parse_args_rejects_a_non_finite_or_out_of_range_number(argv, capsys):
    with pytest.raises(SystemExit) as raised:
        parse_args(argv)

    assert raised.value.code == 2
    assert capsys.readouterr().err


@pytest.mark.parametrize("interval", ["30", "600", "45.5"])
def test_parse_args_accepts_a_watch_interval_inside_the_range(interval):
    assert parse_args(["--watch-interval", interval]).watch_interval == float(interval)


# --- C11 support: the build and the start record ----------------------------------------------------


def git_runner(answers: dict[tuple[str, ...], str]) -> Callable[[Sequence[str]], str]:
    def run(args: Sequence[str]) -> str:
        return answers[tuple(args)]

    return run


def test_read_build_reports_version_commit_and_a_clean_tree():
    runner = git_runner({("rev-parse", "HEAD"): SHA + "\n", ("status", "--porcelain", "--untracked-files=no"): ""})

    build = read_build(runner)

    assert build == {"version": pitwall.__version__, "commit": SHA, "dirty": False}


def test_read_build_reports_a_dirty_tree():
    runner = git_runner(
        {("rev-parse", "HEAD"): SHA, ("status", "--porcelain", "--untracked-files=no"): " M src/pitwall/app.py\n"}
    )

    assert read_build(runner)["dirty"] is True


@pytest.mark.parametrize("error", [FileNotFoundError("git"), subprocess.TimeoutExpired("git", 5)])
def test_read_build_reports_nulls_when_git_is_missing_or_slow(error):
    def run(args: Sequence[str]) -> str:
        raise error

    build = read_build(run)

    assert build["commit"] is None
    assert build["dirty"] is None
    assert build["version"] == pitwall.__version__


def test_read_build_reports_nulls_when_git_fails():
    def run(args: Sequence[str]) -> str:
        raise subprocess.CalledProcessError(128, ["git", *args])

    assert read_build(run) == {"version": pitwall.__version__, "commit": None, "dirty": None}


def test_the_default_git_runner_uses_no_shell_and_a_five_second_timeout(monkeypatch):
    seen: dict[str, Any] = {}

    def fake_run(command, **kwargs):
        seen.update(kwargs, command=command)
        return subprocess.CompletedProcess(command, 0, stdout="abc\n", stderr="")

    monkeypatch.setattr(live_probe.subprocess, "run", fake_run)

    output = live_probe.run_git(["rev-parse", "HEAD"])

    assert output == "abc\n"
    assert seen["command"] == ["git", "rev-parse", "HEAD"]
    assert seen["timeout"] == 5
    assert not seen.get("shell")
    assert seen["check"] is True


def test_probe_start_record_carries_the_settings_the_checks_read_and_the_build():
    args = plan_args(
        "--expect-session",
        "11429",
        "--outage-at",
        "2026-12-04T10:00:00+00:00",
        "--outage-for",
        "45",
        "--rejoin-at",
        "2026-12-04T10:30:00+00:00",
    )
    build = {"version": "0.3.0", "commit": SHA, "dirty": False}

    record = probe_start_record(args, datetime(2026, 12, 4, 9, 0, tzinfo=UTC), build)

    assert record["kind"] == "event"
    assert record["name"] == "probe_start"
    assert record["run"] == 0
    assert record["ts"] == "2026-12-04T09:00:00+00:00"
    assert record["build"] == build
    assert record["settings"]["session"] == 11429
    assert record["settings"]["outage_at"] == "2026-12-04T10:00:00+00:00"
    assert record["settings"]["outage_for"] == 45.0
    assert record["settings"]["rejoin_at"] == "2026-12-04T10:30:00+00:00"


def test_probe_start_record_has_null_drill_settings_when_no_drill_was_asked_for():
    record = probe_start_record(plan_args(), IN_SESSION, {"version": "t", "commit": None, "dirty": None})

    assert record["settings"]["outage_at"] is None
    assert record["settings"]["outage_for"] is None
    assert record["settings"]["rejoin_at"] is None
