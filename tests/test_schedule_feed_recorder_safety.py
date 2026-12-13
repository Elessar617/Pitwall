"""The seams of the feed recorder scheduler: launchctl, the Jolpica fetch, the real environment and the test guard."""

import json
import os
import socket
import subprocess
import time
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import schedule_feed_recorder as sched
from schedule_feed_fakes import (  # noqa: F401 - pytest finds the fixture by name
    UID,
    World,
    at,
    make_race,
    no_real_world,
)

pytestmark = pytest.mark.usefixtures("no_real_world")

LABEL = "dev.pitwall.feed-recorder.2026-23-race"
STATE_TARGET = f"gui/{UID}/{LABEL}"


def race_world(tmp_path: Path) -> World:
    return World(tmp_path, [make_race(start=at(6, 13))])


def test_the_launchd_state_reads_113_as_absent_and_any_other_failure_raises(tmp_path, capsys):
    absent, failing, running, idle = (race_world(tmp_path / name) for name in ("a", "b", "c", "d"))
    failing.launchctl.refuse["print"] = (5, "Operation not permitted")
    running.launchctl.states[LABEL] = "running"
    idle.launchctl.states[LABEL] = "idle"

    codes = [world.main("install") for world in (absent, failing, running, idle)]

    assert codes == [0, 1, 0, 0]
    assert absent.launchctl.verbs() == ["print", "bootstrap"]
    assert capsys.readouterr().err == (
        f"schedule_feed_recorder: cannot read the state of {LABEL} from launchd (5): Operation not permitted\n"
    )
    assert failing.launchctl.verbs() == ["print"]
    assert running.launchctl.verbs() == ["print"]
    assert "bootout" in idle.launchctl.verbs()


def test_the_launchctl_runner_returns_the_code_and_the_output_with_a_time_limit(monkeypatch):
    calls: list[tuple[list[str], dict[str, object]]] = []
    answer = subprocess.CompletedProcess(["x"], 113, "out", "err")

    def fake_run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append((argv, kwargs))
        return answer

    monkeypatch.setattr(subprocess, "run", fake_run)

    done = sched.run_launchctl(["print", STATE_TARGET])

    assert done is answer
    assert calls == [
        (
            [sched.LAUNCHCTL, "print", STATE_TARGET],
            {"capture_output": True, "text": True, "timeout": sched.LAUNCHCTL_TIMEOUT_S, "check": False},
        )
    ]
    assert sched.LAUNCHCTL_TIMEOUT_S == 30.0


@pytest.mark.parametrize(
    "error",
    [OSError("no such program"), subprocess.TimeoutExpired("launchctl", 30.0)],
    ids=["OSError", "TimeoutExpired"],
)
def test_the_launchctl_runner_turns_a_failure_to_run_into_a_launchd_error(monkeypatch, error):
    def fail(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        raise error

    monkeypatch.setattr(subprocess, "run", fail)

    with pytest.raises(sched.LaunchdError, match="cannot run launchctl: ") as raised:
        sched.run_launchctl(["print", STATE_TARGET])

    assert raised.value.__cause__ is error


def test_a_keyboard_interrupt_in_the_launchctl_runner_reaches_the_caller(monkeypatch):
    def interrupt(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess, "run", interrupt)

    with pytest.raises(KeyboardInterrupt):
        sched.run_launchctl(["print", STATE_TARGET])


class Waits:
    """An async wait that records its seconds."""

    def __init__(self) -> None:
        self.seen: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.seen.append(seconds)


def answer_with(status: int, body: bytes = b"", *, error: BaseException | None = None) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if error is not None:
            raise error
        return httpx.Response(status, content=body)

    return httpx.MockTransport(handle)


NO_ROUTE = "no route to the host"
FETCH_FAILURES = {
    "HTTP-503": (answer_with(503), "cannot read the schedule of 2026: HTTP 503", []),
    "network": (
        answer_with(0, error=httpx.ConnectError(NO_ROUTE)),
        "cannot read the schedule of 2026: JolpicaNetworkError",
        [],
    ),
    "bad-json": (answer_with(200, b"not json"), "cannot read the schedule of 2026: DataParseError", []),
    "rate-limit": (answer_with(429), "cannot read the schedule of 2026: RateLimitedError", [1.0, 2.0, 4.0]),
}


def test_the_real_fetch_reads_one_season_through_jolpica(jolpica_payload):
    payload = jolpica_payload("races")
    waits = Waits()

    races = sched.fetch_races(2026, answer_with(200, json.dumps(payload).encode()), waits)

    assert len(races) == len(payload["MRData"]["RaceTable"]["Races"])
    assert waits.seen == []


@pytest.mark.parametrize("failure", FETCH_FAILURES.values(), ids=FETCH_FAILURES.keys())
def test_the_real_fetch_turns_each_jolpica_failure_into_one_exit_4_text(failure):
    transport, text, slept = failure
    waits = Waits()

    with pytest.raises(sched.ScheduleReadError) as raised:
        sched.fetch_races(2026, transport, waits)

    assert str(raised.value) == text
    assert raised.value.exit_code == 4
    assert waits.seen == slept


def test_a_keyboard_interrupt_from_the_jolpica_transport_reaches_the_caller():
    with pytest.raises(KeyboardInterrupt):
        sched.fetch_races(2026, answer_with(0, error=KeyboardInterrupt()), Waits())


def test_the_real_environment_points_at_this_checkout_and_the_user_launch_agents():
    env = sched.real_env()

    assert env.host.repo == Path(sched.__file__).resolve().parent.parent
    assert env.host.agents_dir == Path(os.environ["HOME"]) / "Library" / "LaunchAgents"
    assert env.host.uid == os.getuid()
    assert (env.launchctl, env.fetch, env.sleep, env.tz) == (sched.run_launchctl, sched.fetch_races, time.sleep, None)
    assert env.clock().utcoffset() == timedelta(0)


def test_a_command_path_that_reaches_the_real_world_fails_the_test():
    run, popen = subprocess.run, subprocess.Popen
    with socket.socket() as sock:
        guarded = [
            lambda: sched.run_launchctl(["print", STATE_TARGET]),
            lambda: run(["true"], check=False),
            lambda: popen(["true"]),
            lambda: sock.connect(("127.0.0.1", 9)),
        ]
        for reach in guarded:
            with pytest.raises(pytest.fail.Exception, match="the real world"):
                reach()
