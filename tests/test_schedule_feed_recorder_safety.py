"""The seams of the feed recorder scheduler: launchctl, the Jolpica fetch, the real environment and the test guard."""

import json
import os
import plistlib
import re
import socket
import subprocess
import sys
import time
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import schedule_feed_recorder as sched
from schedule_feed_fakes import (  # noqa: F401 - pytest finds the fixture by name
    UID,
    BrokenStdout,
    FakeLaunchctl,
    World,
    at,
    closed_stringio,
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


@pytest.mark.parametrize(
    ("state", "expected"), [("not running", "idle"), ("running", "running")], ids=["not-running", "running"]
)
def test_the_launchd_state_reads_the_state_line_of_the_real_print_text(tmp_path, state, expected):
    text = f"{STATE_TARGET} = {{\n\tstate = {state}\n}}\n"
    env = replace(
        race_world(tmp_path).env(), launchctl=lambda args: subprocess.CompletedProcess(list(args), 0, text, "")
    )

    assert sched.launchd_state(env, LABEL) == expected


PUBLIC_HELPERS = ("launchd_state", "point_at_null_device", "write_stderr", "open_without_waiting", "whole_number")
# Each old name is the new name of the helper with a leading underscore, so that no literal old name stays in the tests.
OLD_HELPER_NAMES = tuple(
    f"_{name}" for name in ("launchd_state", "point_at_null_device", "stderr", "open_without_waiting", "whole_number")
)


def test_the_helpers_of_a_sibling_script_have_public_names():
    assert all(callable(getattr(sched, name, None)) for name in PUBLIC_HELPERS)
    assert not [name for name in OLD_HELPER_NAMES if hasattr(sched, name)]


@pytest.mark.parametrize("state", ["installed", "kept-running"])
def test_install_job_takes_a_label_and_a_payload(tmp_path, state):
    world = race_world(tmp_path)
    payload = plistlib.dumps({"Label": LABEL})
    if state == "kept-running":
        world.launchctl.states[LABEL] = "running"

    action = sched.install_job(world.env(), LABEL, payload)

    path = world.host().plist_path(LABEL)
    assert action == state
    assert world.launchctl.verbs().count("bootstrap") == (1 if state == "installed" else 0)
    assert (path.read_bytes() == payload) if state == "installed" else not path.exists()


def test_the_fake_launchd_prints_the_real_shape_for_a_loaded_a_running_and_a_lingering_job():
    fake = FakeLaunchctl({LABEL: "idle", "other": "running"})
    idle = fake(["print", STATE_TARGET]).stdout
    running = fake(["print", "gui/501/other"]).stdout
    fake(["bootout", STATE_TARGET])
    lingering = fake(["print", STATE_TARGET]).stdout

    assert idle == lingering == f"{STATE_TARGET} = {{\n\tstate = not running\n}}\n"
    assert running == "gui/501/other = {\n\tstate = running\n}\n"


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


NO_PROGRAM = "/nonexistent/program"


# Each reach calls its function by the full dotted name, with no alias, because an alias hides a program call from grep S6.
def _run_with_subprocess() -> None:
    subprocess.run([NO_PROGRAM], check=False)  # noqa: S603 - the program does not exist and the guard stops the call


def _start_with_popen() -> None:
    subprocess.Popen([NO_PROGRAM])  # noqa: S603 - the program does not exist and the guard stops the call


def _require_guard(function: object, name: str) -> None:
    """Stop the test before a real call when the fixture did not put its guard in place of the function.

    The guard is a refusal function with the name `refuse`. The check is an `if`, because Python with `-O` drops an `assert`
    and then the real call would run.
    """
    if getattr(function, "__name__", "") != "refuse":
        pytest.fail(f"{name} is not the guard of the fixture, so the test stops before the real call")


def _call_fork() -> None:
    # A real `os.fork` at the parent copies the test process. So the call stands after the identity check of the guard.
    # Each `os.spawn*` function calls `os.fork`, so this guard stops them all.
    _require_guard(os.fork, "os.fork")
    os.fork()


def _call_forkpty() -> None:
    # The same rule as for `os.fork`: the call stands after the identity check, because a real call copies the process.
    _require_guard(os.forkpty, "os.forkpty")
    os.forkpty()


def _run_with_os_system() -> None:
    os.system(NO_PROGRAM)  # noqa: S605 - the program does not exist and the guard stops the call  # ty: ignore[deprecated]


def _replace_with_execv() -> None:
    os.execv(NO_PROGRAM, [NO_PROGRAM])  # noqa: S606 - the program does not exist and the guard stops the call


def _replace_with_execve() -> None:
    os.execve(NO_PROGRAM, [NO_PROGRAM], {})  # noqa: S606 - the program does not exist and the guard stops the call


def _connect_with_a_socket() -> None:
    with socket.socket() as sock:
        sock.connect(("127.0.0.1", 9))


def _connect_ex_with_a_socket() -> None:
    with socket.socket() as sock:
        sock.connect_ex(("127.0.0.1", 9))


def _send_to_with_a_udp_socket() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.sendto(b"", ("127.0.0.1", 9))


def _send_message_with_a_udp_socket() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.sendmsg([b""], [], 0, ("127.0.0.1", 9))


def _connect_with_create_connection() -> None:
    # `create_connection` calls the guarded `getaddrinfo`, so only this check shows that its own guard is in place.
    _require_guard(socket.create_connection, "socket.create_connection")
    socket.create_connection(("127.0.0.1", 9))


# Each id holds the name of the guard that its reach must hit, and the reach. The refusal text of the guard holds that
# name, so a guard that stands on the wrong line is seen. A reach uses arguments that stay on this Mac: no program of
# that name exists, and the name and the address are the loopback.
REACHES = {
    "run_launchctl": ("subprocess.run", lambda: sched.run_launchctl(["print", STATE_TARGET])),
    "subprocess.run": ("subprocess.run", _run_with_subprocess),
    "subprocess.Popen": ("subprocess.Popen", _start_with_popen),
    "socket.connect": ("socket.socket.connect", _connect_with_a_socket),
    "os.posix_spawn": ("os.posix_spawn", lambda: os.posix_spawn(NO_PROGRAM, [NO_PROGRAM], {})),
    "os.posix_spawnp": ("os.posix_spawnp", lambda: os.posix_spawnp(NO_PROGRAM, [NO_PROGRAM], {})),
    "socket.getaddrinfo": ("socket.getaddrinfo", lambda: socket.getaddrinfo("localhost", 9)),
    "socket.create_connection": ("socket.create_connection", _connect_with_create_connection),
    "socket.connect_ex": ("socket.socket.connect_ex", _connect_ex_with_a_socket),
    "os.fork": ("os.fork", _call_fork),
    "os.forkpty": ("os.forkpty", _call_forkpty),
    "socket.sendto": ("socket.socket.sendto", _send_to_with_a_udp_socket),
    "socket.sendmsg": ("socket.socket.sendmsg", _send_message_with_a_udp_socket),
    "os.system": ("os.system", _run_with_os_system),
    "os.execv": ("os.execv", _replace_with_execv),
    "os.execve": ("os.execve", _replace_with_execve),
    "socket.gethostbyname": ("socket.gethostbyname", lambda: socket.gethostbyname("localhost")),
    "socket.gethostbyname_ex": ("socket.gethostbyname_ex", lambda: socket.gethostbyname_ex("localhost")),
    "socket.gethostbyaddr": ("socket.gethostbyaddr", lambda: socket.gethostbyaddr("127.0.0.1")),
    "socket.getnameinfo": ("socket.getnameinfo", lambda: socket.getnameinfo(("127.0.0.1", 9), 0)),
}


@pytest.mark.parametrize(("guard", "reach"), REACHES.values(), ids=REACHES.keys())
def test_a_command_path_that_reaches_the_real_world_fails_the_test(guard, reach):
    refusal = rf"\Aa test reached the real world through {re.escape(guard)}\Z"
    with pytest.raises(pytest.fail.Exception, match=refusal):
        reach()


# A stand-in with another name than `refuse` takes the place of each guard that has a check before its real call.
UNGUARDED = {
    "os.fork": (os, "fork", _call_fork),
    "os.forkpty": (os, "forkpty", _call_forkpty),
    "socket.create_connection": (socket, "create_connection", _connect_with_create_connection),
}


@pytest.mark.parametrize(("owner", "name", "reach"), UNGUARDED.values(), ids=UNGUARDED.keys())
def test_a_missing_guard_stops_a_reach_before_the_real_call(monkeypatch, owner, name, reach):
    calls: list[tuple[object, ...]] = []

    def unguarded(*args: object, **kwargs: object) -> None:
        calls.append(args)

    monkeypatch.setattr(owner, name, unguarded)

    with pytest.raises(pytest.fail.Exception):
        reach()

    assert calls == []


def raising(error: BaseException):
    def fetch(year: int) -> list:
        raise error

    return fetch


CRASH_TEXT = "a crash in the schedule reader"
MAPPED_ERRORS = {
    "ScheduleError-1": (sched.ScheduleError("a job was refused"), 1),
    "ScheduleReadError-4": (sched.ScheduleReadError("the schedule is gone"), 4),
    "RuntimeError-70": (RuntimeError(CRASH_TEXT), 70),
    "KeyboardInterrupt": (KeyboardInterrupt(), None),
    "SystemExit": (SystemExit(3), None),
}


@pytest.mark.parametrize("case", MAPPED_ERRORS.values(), ids=MAPPED_ERRORS.keys())
def test_main_maps_each_error_class_to_its_exit_code(tmp_path, capsys, case):
    error, code = case
    env = replace(race_world(tmp_path).env(), fetch=raising(error))

    if code is None:
        with pytest.raises(type(error)):
            sched.main(["install"], env)
        captured = capsys.readouterr()
        assert (captured.out, captured.err) == ("", "")
        return
    result = sched.main(["install"], env)

    shown = capsys.readouterr().err
    assert result == code
    if code == 70:
        assert "Traceback" in shown
        assert f"RuntimeError: {CRASH_TEXT}" in shown
    else:
        assert shown == f"schedule_feed_recorder: {error}\n"


def test_an_internal_error_with_a_closed_stderr_gives_70(tmp_path, monkeypatch):
    env = replace(race_world(tmp_path).env(), fetch=raising(RuntimeError(CRASH_TEXT)))
    monkeypatch.setattr(sys, "stderr", closed_stringio())

    result = sched.main(["install"], env)

    assert result == 70


CALL_FAILED = "a call of the test failed on purpose"


def recording_open(given: list[int]):
    """An `os.open` that gives back the real descriptor and writes it in `given`, so a test can see if it is closed."""
    real_open = os.open

    def open_and_record(path: str, flags: int) -> int:
        descriptor = real_open(path, flags)
        given.append(descriptor)
        return descriptor

    return open_and_record


def assert_closed(descriptor: int) -> None:
    with pytest.raises(OSError, match="Bad file descriptor"):
        os.fstat(descriptor)


def test_the_null_device_helper_returns_when_os_open_raises(tmp_path, monkeypatch):
    path = tmp_path / "stream.txt"

    def failing_open(*args: object, **kwargs: object) -> int:
        raise OSError(CALL_FAILED)

    with path.open("w", encoding="utf-8") as stream, monkeypatch.context() as patch:
        patch.setattr(os, "open", failing_open)

        sched.point_at_null_device(stream)

        stream.write("later text")
    assert path.read_text(encoding="utf-8") == "later text"


def test_the_null_device_helper_closes_its_descriptor_when_os_dup2_raises(tmp_path, monkeypatch):
    path = tmp_path / "stream.txt"
    given: list[int] = []

    def failing_dup2(*args: object, **kwargs: object) -> int:
        raise OSError(CALL_FAILED)

    with path.open("w", encoding="utf-8") as stream, monkeypatch.context() as patch:
        patch.setattr(os, "open", recording_open(given))
        patch.setattr(os, "dup2", failing_dup2)

        sched.point_at_null_device(stream)

        stream.write("later text")
    assert path.read_text(encoding="utf-8") == "later text"
    assert len(given) == 1
    assert_closed(given[0])


def test_the_null_device_helper_returns_when_os_close_raises_after_it_closed(tmp_path, monkeypatch):
    path = tmp_path / "stream.txt"
    given: list[int] = []
    real_close = os.close

    def close_then_fail(descriptor: int) -> None:
        real_close(descriptor)
        raise OSError(CALL_FAILED)

    with path.open("w", encoding="utf-8") as stream, monkeypatch.context() as patch:
        patch.setattr(os, "open", recording_open(given))
        patch.setattr(os, "close", close_then_fail)

        sched.point_at_null_device(stream)

    assert len(given) == 1
    assert_closed(given[0])


class DescriptorStream:
    """A stream whose `fileno()` gives the value that a test chose, and that has no real descriptor."""

    def __init__(self, descriptor: object) -> None:
        self.descriptor = descriptor

    def fileno(self) -> object:
        return self.descriptor


@pytest.mark.parametrize("descriptor", [2**31, 2**63], ids=["2**31", "2**63"])
def test_the_null_device_helper_stops_a_descriptor_outside_the_c_int_range(monkeypatch, descriptor):
    given: list[int] = []
    monkeypatch.setattr(os, "open", recording_open(given))

    result = sched.point_at_null_device(DescriptorStream(descriptor))

    assert result is None
    assert len(given) == 1
    assert_closed(given[0])


def test_the_null_device_helper_docstring_names_each_error_class():
    doc = sched.point_at_null_device.__doc__ or ""

    assert all(name in doc for name in ("OSError", "ValueError", "OverflowError", "TypeError"))
    assert "raises nothing" not in doc


def test_a_fileno_that_gives_no_int_still_raises_type_error_and_leaks_no_descriptor(monkeypatch):
    given: list[int] = []
    monkeypatch.setattr(os, "open", recording_open(given))

    with pytest.raises(TypeError):
        sched.point_at_null_device(DescriptorStream(None))

    assert len(given) == 1
    assert_closed(given[0])


DAYS_TEXT = "argument --days: must be a whole number from 1 to 30"
MINUTES_TEXT = "argument --in-minutes: must be a whole number from 1 to 60"
LABEL_TEXT = "argument LABEL: not a feed recorder job label"
PREFIX = "dev.pitwall.feed-recorder."
# int() reads each of these as 3, so only a pattern with [0-9] refuses them.
ARABIC_INDIC_3 = "\u0663"
FULLWIDTH_3 = "\uff13"
ARABIC_INDIC_2026 = "".join(chr(0x0660 + int(digit)) for digit in "2026")
BAD_ARGUMENTS = {
    "days-0": (["install", "--days", "0"], DAYS_TEXT),
    "days-31": (["install", "--days", "31"], DAYS_TEXT),
    "days--1": (["install", "--days", "-1"], DAYS_TEXT),
    "days-abc": (["install", "--days", "abc"], DAYS_TEXT),
    "days-empty": (["install", "--days", ""], DAYS_TEXT),
    "days-1.5": (["install", "--days", "1.5"], DAYS_TEXT),
    "minutes-0": (["selftest", "--in-minutes", "0"], MINUTES_TEXT),
    "minutes-61": (["selftest", "--in-minutes", "61"], MINUTES_TEXT),
    "minutes-abc": (["selftest", "--in-minutes", "abc"], MINUTES_TEXT),
    "days-arabic-indic-digit": (["install", "--days", ARABIC_INDIC_3], DAYS_TEXT),
    "days-fullwidth-digit": (["install", "--days", FULLWIDTH_3], DAYS_TEXT),
    "minutes-arabic-indic-digit": (["selftest", "--in-minutes", ARABIC_INDIC_3], MINUTES_TEXT),
    "minutes-fullwidth-digit": (["selftest", "--in-minutes", FULLWIDTH_3], MINUTES_TEXT),
    "label-other-prefix": (["uninstall", "dev.pitwall.live-probe.2026-23-race"], LABEL_TEXT),
    "label-upper-case": (["uninstall", f"{PREFIX}2026-23-Race"], LABEL_TEXT),
    "label-dot-dot-slash": (["uninstall", "../x"], LABEL_TEXT),
    "label-trailing-line-feed": (["uninstall", f"{PREFIX}2026-23-race\n"], LABEL_TEXT),
    "label-129-characters": (["uninstall", f"{PREFIX}2026-1-{'a' * 96}"], LABEL_TEXT),
    "label-arabic-indic-digits": (["uninstall", f"{PREFIX}{ARABIC_INDIC_2026}-1-race"], LABEL_TEXT),
    "unknown-command": (["frobnicate"], None),
    "no-command": ([], None),
    "unknown-option": (["install", "--frobnicate"], None),
    "status-dry-run": (["status", "--dry-run"], None),
    "selftest-days": (["selftest", "--days", "3"], None),
}


@pytest.mark.parametrize("case", BAD_ARGUMENTS.values(), ids=BAD_ARGUMENTS.keys())
def test_a_bad_argument_exits_2_with_usage_and_no_traceback(tmp_path, capsys, case):
    argv, text = case
    world = World(tmp_path)

    with pytest.raises(SystemExit) as refused:
        sched.main(argv, world.env())

    shown = capsys.readouterr().err
    assert refused.value.code == 2
    assert "usage:" in shown
    assert "Traceback" not in shown
    if text is not None:
        assert f"schedule_feed_recorder.py: error: {text}\n" in shown
    assert world.launchctl.calls == []


def test_a_system_that_is_not_macos_exits_2_before_any_other_act(monkeypatch, capsys):
    def fail_real_env() -> sched.Env:
        pytest.fail("the real environment was built on a system that is not macOS")

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sched, "real_env", fail_real_env)

    code = sched.main(["status"])

    assert code == 2
    assert capsys.readouterr().err == "schedule_feed_recorder: launchd is a macOS service, this system is not macOS\n"


NO_HOME_TEXT = "Could not determine home directory."


def test_a_missing_home_folder_exits_2(monkeypatch, capsys):
    def no_home() -> Path:
        raise RuntimeError(NO_HOME_TEXT)

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(Path, "home", no_home)

    code = sched.main(["status"])

    assert code == 2
    assert capsys.readouterr().err == "schedule_feed_recorder: the home folder is unknown\n"


def test_the_docstring_and_the_help_list_each_exit_code(tmp_path, capsys):
    with pytest.raises(SystemExit) as helped:
        sched.main(["--help"], World(tmp_path).env())

    shown = capsys.readouterr().out
    assert helped.value.code == 0
    assert sched.EXIT_CODES_TEXT in (sched.__doc__ or "")
    assert sched.EXIT_CODES_TEXT in shown
    assert all(command in shown for command in ("install", "selftest", "status", "uninstall"))


EXIT_CAUSES = {
    "done": 0,
    "launchd-refused": 1,
    "no-project-python": 2,
    "nothing-to-do": 3,
    "schedule-unreadable": 4,
    "internal-error": 70,
    "output-closed": 74,
}


def make_cause(tmp_path: Path, cause: str, monkeypatch: pytest.MonkeyPatch) -> tuple[sched.Env, int]:
    """One world for each documented exit code, with the cause of that code. Return the env and the code."""
    world = race_world(tmp_path)
    if cause == "launchd-refused":
        world.launchctl.refuse["bootstrap"] = (5, "Bootstrap failed")
    if cause == "no-project-python":
        (world.repo / ".venv" / "bin" / "python").unlink()
    if cause == "nothing-to-do":
        world.races = []
    env = world.env()
    if cause == "output-closed":
        monkeypatch.setattr(sys, "stdout", BrokenStdout("write"))
    if cause == "schedule-unreadable":
        env = replace(env, fetch=raising(sched.ScheduleReadError("the schedule is gone")))
    if cause == "internal-error":
        env = replace(env, fetch=raising(RuntimeError(CRASH_TEXT)))
    return env, EXIT_CAUSES[cause]


@pytest.mark.parametrize("cause", EXIT_CAUSES.keys())
def test_the_exit_code_table_is_complete(tmp_path, capsys, monkeypatch, cause):
    env, code = make_cause(tmp_path, cause, monkeypatch)

    assert sched.main(["install"], env) == code
    assert (
        code
        == {
            0: sched.EXIT_DONE,
            1: sched.EXIT_LAUNCHD,
            2: sched.EXIT_USAGE,
            3: sched.EXIT_NOTHING,
            4: sched.EXIT_SCHEDULE,
            70: sched.EXIT_INTERNAL,
            74: sched.EXIT_OUTPUT,
        }[code]
    )
    assert f"{code} " in sched.EXIT_CODES_TEXT
    assert (capsys.readouterr().err == "") == (code == 0)
