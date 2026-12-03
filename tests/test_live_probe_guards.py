"""Behavior tests for the probe guards: a probe defect, the outage window, signals, and the watchdog."""

import asyncio
import json
from datetime import timedelta
from typing import Any, ClassVar

import live_probe
import pytest
from live_probe import Outage, main, parse_args
from live_probe_checks import SPONSOR_LIMITS, analyze, check_crash
from test_live_probe import (  # noqa: F401 - build_probe is a pytest fixture shared from the sibling module
    IN_SESSION,
    SESSION_END,
    SESSION_START,
    build_probe,
    of_kind,
    openf1_handler,
)


def stub_run_environment(monkeypatch, *, handlers=None):
    """Replace the parts of `_run` that touch git and the signal loop."""
    monkeypatch.setattr(live_probe, "install_stop_handlers", handlers or (lambda loop, task: None))
    monkeypatch.setattr(live_probe, "read_build", lambda: {"version": "t", "commit": None, "dirty": None})


def raising_probe(error: BaseException):
    async def raise_it(probe, plan):
        raise error

    return raise_it


class FakeTimer:
    """Stand-in for threading.Timer: it records its use and never starts a thread."""

    instances: ClassVar[list["FakeTimer"]] = []

    def __init__(self, interval: float, function: Any) -> None:
        self.interval = interval
        self.function = function
        self.daemon = False
        self.started = False
        self.cancelled = False
        FakeTimer.instances.append(self)

    def start(self) -> None:
        self.started = True

    def cancel(self) -> None:
        self.cancelled = True


@pytest.fixture
def fake_timers(monkeypatch):
    FakeTimer.instances = []
    real_arm = live_probe.arm_watchdog

    def arm_with_fake_timer(limit_s: float):
        return real_arm(limit_s, timer=FakeTimer, kill=lambda code: None)

    monkeypatch.setattr(live_probe, "arm_watchdog", arm_with_fake_timer)
    return FakeTimer.instances


# --- a defect in the probe keeps the report ---------------------------------------------


async def test_run_writes_the_report_and_records_a_probe_error_when_the_session_part_raises(
    tmp_path, monkeypatch, capsys, fake_timers
):
    stub_run_environment(monkeypatch)
    monkeypatch.setattr(live_probe, "probe_session", raising_probe(RuntimeError("the probe broke")))

    code = await live_probe._run(parse_args(["--out-dir", str(tmp_path), "--max-duration", "900"]))

    (run_dir,) = tmp_path.iterdir()
    assert (run_dir / "REPORT.md").exists()
    assert (run_dir / "summary.json").exists()
    events = [json.loads(line) for line in (run_dir / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]
    (failure,) = [e for e in events if e.get("name") == "probe_error"]
    assert failure["run"] == 0
    assert failure["error"] == "RuntimeError: the probe broke"
    assert code == 70
    captured = capsys.readouterr()
    assert "Traceback" in captured.err
    assert "RuntimeError: the probe broke" in captured.err
    assert '"exit_code": 70' in captured.out


def probe_error_event(**over):
    return {"kind": "event", "ts": IN_SESSION.isoformat(), "name": "probe_error", "run": 0, **over}


def test_crash_check_fails_and_names_the_probe_error():
    check = check_crash([probe_error_event(error="KeyError: 'date'")])
    assert check.verdict == "fail"
    assert "KeyError: 'date'" in check.evidence


def test_exit_code_is_internal_error_for_a_probe_error_before_every_other_rule():
    denied = {
        "kind": "http",
        "phase": "run-1",
        "ts": IN_SESSION.isoformat(),
        "path": "/v1/position",
        "query": "",
        "status": 401,
    }
    for records in ([probe_error_event(error="x")], [denied, probe_error_event(error="x")]):
        summary = analyze(records, SPONSOR_LIMITS, SESSION_START, SESSION_END)
        assert summary.exit_code == 70


def test_analyze_of_a_saved_ledger_with_a_probe_error_exits_with_70(tmp_path, capsys):
    (tmp_path / "ledger.jsonl").write_text(json.dumps(probe_error_event(error="x")) + "\n", encoding="utf-8")

    code = main(["--analyze", str(tmp_path)])

    assert code == 70
    assert (tmp_path / "summary.json").exists()
    assert '"exit_code": 70' in capsys.readouterr().out


# --- the outage window needs a sample inside it -------------------------------------------


def outage_names(probe) -> list[str]:
    return [e["name"] for e in of_kind(probe, "event")]


def test_mark_outage_leaves_no_event_when_no_sample_fell_inside_the_window(build_probe, excerpt_dir):  # noqa: F811 - pytest fixture shared from the sibling module
    outage = Outage(IN_SESSION + timedelta(seconds=25), IN_SESSION + timedelta(seconds=50))
    probe = build_probe(lambda fake: openf1_handler(excerpt_dir, fake), IN_SESSION, outage=outage)

    live_probe._mark_outage(probe, 2, IN_SESSION + timedelta(seconds=80))

    assert outage_names(probe) == []


def test_mark_outage_records_the_start_inside_the_window_and_the_end_after_it(build_probe, excerpt_dir):  # noqa: F811 - pytest fixture shared from the sibling module
    outage = Outage(IN_SESSION + timedelta(seconds=25), IN_SESSION + timedelta(seconds=50))
    probe = build_probe(lambda fake: openf1_handler(excerpt_dir, fake), IN_SESSION, outage=outage)

    live_probe._mark_outage(probe, 1, IN_SESSION + timedelta(seconds=10))
    assert outage_names(probe) == []
    live_probe._mark_outage(probe, 1, IN_SESSION + timedelta(seconds=30))
    assert outage_names(probe) == ["outage_start"]
    live_probe._mark_outage(probe, 1, IN_SESSION + timedelta(seconds=35))
    assert outage_names(probe) == ["outage_start"]
    live_probe._mark_outage(probe, 1, IN_SESSION + timedelta(seconds=50))
    assert outage_names(probe) == ["outage_start", "outage_end"]
    live_probe._mark_outage(probe, 1, IN_SESSION + timedelta(seconds=60))
    assert outage_names(probe) == ["outage_start", "outage_end"]


# --- signals ------------------------------------------------------------------------------


async def test_run_installs_the_stop_handlers_before_it_creates_anything(tmp_path, monkeypatch, fake_timers):
    seen: list[list[str]] = []

    def record_install(loop, task):
        seen.append([path.name for path in tmp_path.iterdir()])

    stub_run_environment(monkeypatch, handlers=record_install)
    monkeypatch.setattr(live_probe, "probe_session", raising_probe(asyncio.CancelledError()))

    await live_probe._run(parse_args(["--out-dir", str(tmp_path), "--max-duration", "900"]))

    assert seen == [[]]


async def test_run_still_writes_the_report_when_a_signal_cancels_the_transport_close(
    tmp_path, monkeypatch, capsys, fake_timers
):
    class CancelOnClose:
        async def aclose(self) -> None:
            task = asyncio.current_task()
            assert task is not None
            task.cancel()
            await asyncio.sleep(0)

    async def finish_at_once(probe, plan):
        return None

    stub_run_environment(monkeypatch)
    monkeypatch.setattr(live_probe, "probe_session", finish_at_once)
    monkeypatch.setattr(live_probe.httpx, "AsyncHTTPTransport", CancelOnClose)

    code = await live_probe._run(parse_args(["--out-dir", str(tmp_path), "--max-duration", "900"]))

    (run_dir,) = tmp_path.iterdir()
    assert (run_dir / "REPORT.md").exists()
    assert '"exit_code"' in capsys.readouterr().out
    assert code in (0, 1, 3, 4, 5)
    current = asyncio.current_task()
    assert current is not None
    assert current.cancelling() == 0


# --- the watchdog -------------------------------------------------------------------------


def test_arm_watchdog_starts_a_daemon_timer_for_the_interval():
    timer = live_probe.arm_watchdog(1234.0, timer=FakeTimer, kill=lambda code: None)

    assert isinstance(timer, FakeTimer)
    assert (timer.interval, timer.daemon, timer.started) == (1234.0, True, True)
    assert live_probe.WATCHDOG_GRACE_S == 300.0


def test_the_watchdog_writes_one_stderr_line_and_kills_the_process_with_the_internal_code(capsys):
    killed: list[int] = []
    timer = live_probe.arm_watchdog(10.0, timer=FakeTimer, kill=killed.append)

    assert isinstance(timer, FakeTimer)
    timer.function()

    assert killed == [70]
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1
    assert "watchdog" in lines[0]


async def test_run_arms_the_watchdog_for_the_backstop_limit_plus_the_grace_and_cancels_it(
    tmp_path, monkeypatch, fake_timers
):
    stub_run_environment(monkeypatch)

    async def finish_at_once(probe, plan):
        return None

    monkeypatch.setattr(live_probe, "probe_session", finish_at_once)

    await live_probe._run(parse_args(["--out-dir", str(tmp_path), "--max-duration", "900"]))

    (timer,) = fake_timers
    expected = 900 + live_probe.BACKSTOP_GRACE_S + live_probe.WATCHDOG_GRACE_S
    assert timer.interval == pytest.approx(expected, abs=10)
    assert timer.started
    assert timer.cancelled


async def test_run_cancels_the_watchdog_after_a_probe_error(tmp_path, monkeypatch, fake_timers):
    stub_run_environment(monkeypatch)
    monkeypatch.setattr(live_probe, "probe_session", raising_probe(RuntimeError("boom")))

    await live_probe._run(parse_args(["--out-dir", str(tmp_path), "--max-duration", "900"]))

    (timer,) = fake_timers
    assert timer.cancelled
