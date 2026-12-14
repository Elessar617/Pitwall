"""The install and selftest commands of the feed recorder scheduler, through main with a fake launchd."""

import json
import os
import plistlib
import shutil
import signal
import stat
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
import schedule_feed_recorder as sched
from schedule_feed_fakes import (  # noqa: F401 - pytest finds the fixture by name
    CLOSED_STDOUTS,
    UID,
    World,
    abu_dhabi_weekend,
    at,
    make_race,
    no_real_world,
)

pytestmark = pytest.mark.usefixtures("no_real_world")

LABEL = "dev.pitwall.feed-recorder.2026-23-race"
KEYS = ["action", "label", "season", "round", "session", "fires_local", "fires_utc", "ends_utc", "out_dir"]
SELFTEST_KEYS = ["action", "label", "fires_local", "fires_utc", "ends_utc", "out_dir"]
SELFTEST_LABEL = "dev.pitwall.feed-recorder.selftest"
NO_ROUTE = "no route to the host"


def race_world(tmp_path: Path) -> World:
    return World(tmp_path, [make_race(start=at(6, 13))])


def golden_row(world: World, action: str) -> dict[str, object]:
    return {
        "action": action,
        "label": LABEL,
        "season": 2026,
        "round": 23,
        "session": "Race",
        "fires_local": "2026-12-06T16:40+04:00",
        "fires_utc": "2026-12-06T12:40:00Z",
        "ends_utc": "2026-12-06T16:30:00Z",
        "out_dir": f"{world.repo}/data/live-validation/feed/2026-12-06-race",
    }


def rows(capsys: pytest.CaptureFixture[str]) -> list[dict[str, object]]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def error_line(text: str) -> str:
    return f"schedule_feed_recorder: {text}\n"


def test_install_writes_and_loads_one_job_per_session(tmp_path, capsys):
    world = race_world(tmp_path)

    code = world.main("install")

    plist = world.agents / f"{LABEL}.plist"
    assert code == 0
    assert rows(capsys) == [golden_row(world, "installed")]
    assert plistlib.loads(plist.read_bytes())["Label"] == LABEL
    assert world.launchctl.calls == [["print", f"gui/{UID}/{LABEL}"], ["bootstrap", f"gui/{UID}", str(plist)]]


def test_install_rows_have_exactly_these_keys_in_this_order(tmp_path, capsys):
    installed, kept, dry = (race_world(tmp_path / name) for name in ("a", "b", "c"))
    kept.launchctl.states[LABEL] = "running"

    codes = [installed.main("install"), kept.main("install"), dry.main("install", "--dry-run")]

    shown = rows(capsys)
    assert codes == [0, 0, 0]
    assert [row["action"] for row in shown] == ["installed", "kept-running", "would-install"]
    assert all(list(row) == KEYS for row in shown)


def test_install_dry_run_shows_the_jobs_and_changes_nothing(tmp_path, capsys):
    world = race_world(tmp_path)

    code = world.main("install", "--dry-run")

    assert code == 0
    assert rows(capsys) == [golden_row(world, "would-install")]
    assert world.launchctl.calls == []
    assert not world.agents.exists()
    assert not (world.repo / "data").exists()


def test_install_makes_the_log_and_agents_folders(tmp_path):
    world = race_world(tmp_path)

    world.main("install")

    assert world.agents.is_dir()
    assert world.host().log_dir.is_dir()


def test_install_replaces_a_job_that_is_loaded_and_idle(tmp_path):
    world = race_world(tmp_path)
    world.launchctl.states[LABEL] = "idle"

    code = world.main("install")

    verbs = world.launchctl.verbs()
    assert code == 0
    assert verbs.index("bootout") < verbs.index("bootstrap")
    assert world.launchctl.states[LABEL] == "idle"
    assert (world.agents / f"{LABEL}.plist").exists()


def installed_world(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> tuple[World, Path, bytes]:
    """A world after one install: the job is loaded and idle, and its file holds the payload."""
    world = race_world(tmp_path)
    assert world.main("install") == 0
    capsys.readouterr()
    path = world.agents / f"{LABEL}.plist"
    world.launchctl.calls.clear()
    return world, path, path.read_bytes()


def test_a_second_install_keeps_an_idle_job_whose_property_list_is_the_same(tmp_path, capsys):
    world, path, payload = installed_world(tmp_path, capsys)
    inode = path.stat().st_ino

    code = world.main("install")

    assert code == 0
    assert rows(capsys) == [golden_row(world, "unchanged")]
    assert world.launchctl.calls == [["print", f"gui/{UID}/{LABEL}"]]
    assert (path.stat().st_ino, path.read_bytes()) == (inode, payload)


# One other state of the job file for each id. `longer` is the payload and one byte, the edge of the bounded read.
OTHER_FILES: dict[str, Callable[[bytes], bytes | None]] = {
    "other-bytes": lambda payload: payload[:-1] + b"X",
    "longer": lambda payload: payload + b"\n",
    "shorter": lambda payload: payload[:-1],
    "empty": lambda payload: b"",
    "missing": lambda payload: None,
}


@pytest.mark.parametrize("make_file", OTHER_FILES.values(), ids=OTHER_FILES.keys())
def test_an_idle_job_with_another_file_is_replaced(tmp_path, capsys, make_file):
    world, path, payload = installed_world(tmp_path, capsys)
    other = make_file(payload)
    if other is None:
        path.unlink()
    else:
        path.write_bytes(other)

    code = world.main("install")

    verbs = world.launchctl.verbs()
    assert code == 0
    assert rows(capsys) == [golden_row(world, "installed")]
    assert verbs.index("bootout") < verbs.index("bootstrap")
    assert path.read_bytes() == payload


def _set_mode(mode: int) -> Callable[[Path, bytes], Path | None]:
    def damage(path: Path, payload: bytes) -> Path | None:
        path.chmod(mode)
        return None

    return damage


def _replace_with_link(path: Path, payload: bytes) -> Path | None:
    """Put a link in place of the file. The target holds the same bytes with mode 0644."""
    target = path.parent.parent / "target.plist"
    target.write_bytes(payload)
    target.chmod(0o644)
    path.unlink()
    path.symlink_to(target)
    return target


# The file keeps the new bytes in each id, and only its kind or its mode differs from a plain file with mode 0644.
NOT_PLAIN_FILES: dict[str, Callable[[Path, bytes], Path | None]] = {
    "group-writable": _set_mode(0o664),
    "world-writable": _set_mode(0o666),
    "owner-only": _set_mode(0o600),
    "symlink": _replace_with_link,
}


@pytest.mark.parametrize("damage", NOT_PLAIN_FILES.values(), ids=NOT_PLAIN_FILES.keys())
def test_an_idle_job_whose_file_holds_the_same_bytes_is_replaced_when_it_is_not_a_plain_file_with_mode_0644(
    tmp_path, capsys, damage
):
    world, path, payload = installed_world(tmp_path, capsys)
    target = damage(path, payload)

    code = world.main("install")

    verbs = world.launchctl.verbs()
    assert code == 0
    assert rows(capsys) == [golden_row(world, "installed")]
    assert verbs.index("bootout") < verbs.index("bootstrap")
    assert path.is_file()
    assert not path.is_symlink()
    assert (stat.S_IMODE(path.stat().st_mode), path.read_bytes()) == (0o644, payload)
    if target is not None:
        assert (stat.S_IMODE(target.stat().st_mode), target.read_bytes()) == (0o644, payload)


def test_a_job_that_launchd_does_not_hold_is_loaded_when_its_file_is_the_same(tmp_path, capsys):
    world, path, payload = installed_world(tmp_path, capsys)
    del world.launchctl.states[LABEL]

    code = world.main("install")

    assert code == 0
    assert rows(capsys) == [golden_row(world, "installed")]
    assert world.launchctl.verbs() == ["print", "bootstrap"]
    assert path.read_bytes() == payload


def test_a_second_install_loads_the_job_again_when_the_log_folder_is_gone(tmp_path, capsys):
    world, _path, _payload = installed_world(tmp_path, capsys)
    shutil.rmtree(world.host().log_dir)

    code = world.main("install")

    assert code == 0
    assert rows(capsys) == [golden_row(world, "installed")]
    assert world.host().log_dir.is_dir()


FIFO_WAIT_LIMIT_S = 5  # The timer stops an install that waits on a FIFO. A run with no wait ends in far less time.


def test_install_does_not_wait_on_a_job_file_that_is_a_fifo(tmp_path, capsys):
    world, path, payload = installed_world(tmp_path, capsys)
    path.unlink()
    os.mkfifo(path)

    def on_timer(signum, frame):
        # pytest.fail raises a BaseException, so the command runner does not catch it.
        pytest.fail("install waited on a FIFO")

    old_handler = signal.signal(signal.SIGALRM, on_timer)
    signal.alarm(FIFO_WAIT_LIMIT_S)
    try:
        code = world.main("install")
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old_handler)

    assert code == 0
    assert rows(capsys) == [golden_row(world, "installed")]
    assert path.is_file()
    assert path.read_bytes() == payload


def test_install_waits_until_launchd_lets_go_of_the_old_job(tmp_path):
    world = race_world(tmp_path)
    world.launchctl.states[LABEL] = "idle"
    world.launchctl.lingering = 3

    code = world.main("install")

    assert code == 0
    assert world.sleeps == [sched.UNLOAD_PAUSE_S] * 3


def test_install_fails_when_the_old_job_never_unloads(tmp_path, capsys):
    world = race_world(tmp_path)
    world.launchctl.states[LABEL] = "idle"
    world.launchctl.stuck.add(LABEL)

    code = world.main("install")

    calls = world.launchctl.calls
    after_bootout = calls[calls.index(["bootout", f"gui/{UID}/{LABEL}"]) + 1 :]
    assert code == 1
    assert capsys.readouterr().err == error_line(f"launchd still holds {LABEL} after the bootout")
    assert after_bootout == [["print", f"gui/{UID}/{LABEL}"]] * sched.UNLOAD_ATTEMPTS
    assert world.sleeps == [sched.UNLOAD_PAUSE_S] * sched.UNLOAD_ATTEMPTS
    assert world.plist_files() == []


def test_install_leaves_a_running_job_alone(tmp_path, capsys):
    world = race_world(tmp_path)
    world.launchctl.states[LABEL] = "running"

    code = world.main("install")

    assert code == 0
    assert [row["action"] for row in rows(capsys)] == ["kept-running"]
    assert world.launchctl.verbs() == ["print"]
    assert world.plist_files() == []


@pytest.mark.parametrize("failure", ["refused", "KeyboardInterrupt"])
def test_install_leaves_no_file_when_launchd_refuses_the_job(tmp_path, capsys, failure):
    world = race_world(tmp_path)
    if failure == "refused":
        world.launchctl.refuse["bootstrap"] = (5, "Bootstrap failed: 5: Input/output error")
        code = world.main("install")
        assert code == 1
        assert "failed (5): Bootstrap failed: 5: Input/output error" in capsys.readouterr().err
    else:
        world.launchctl.raises["bootstrap"] = KeyboardInterrupt()
        with pytest.raises(KeyboardInterrupt):
            world.main("install")

    assert world.plist_files() == []


def test_install_serializes_every_job_before_it_installs_any(tmp_path, capsys):
    world = race_world(tmp_path)
    bad_host = sched.Host(repo=world.repo / "bad\0folder", agents_dir=world.agents, uid=UID)

    code = sched.main(["install"], world.env(bad_host))

    assert code == 1
    assert f"{LABEL} cannot be stored in a property list" in capsys.readouterr().err
    assert world.launchctl.calls == []
    assert not world.agents.exists()


@dataclass(frozen=True)
class Outcome:
    """What a failure case expects: an exit code, or an exception that reaches the caller."""

    code: int | None = None
    raises: type[BaseException] | None = None


def set_umask(request: pytest.FixtureRequest, value: int) -> None:
    previous = os.umask(value)
    request.addfinalizer(lambda: os.umask(previous))


def umask_077(world: World, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Outcome:
    set_umask(request, 0o077)
    return Outcome(code=0)


def umask_000(world: World, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Outcome:
    set_umask(request, 0o000)
    return Outcome(code=0)


def write_fails(world: World, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Outcome:
    world.agents.mkdir()
    world.agents.chmod(0o500)
    request.addfinalizer(lambda: world.agents.chmod(0o700))
    return Outcome(code=1)


def replace_fails(world: World, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Outcome:
    (world.agents / f"{LABEL}.plist").mkdir(parents=True)
    return Outcome(code=1)


def interrupt_the_replace(world: World, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Outcome:
    def interrupt(self: Path, target: Path) -> Path:
        raise KeyboardInterrupt

    monkeypatch.setattr(Path, "replace", interrupt)
    return Outcome(raises=KeyboardInterrupt)


FILE_CASES = {
    "umask-077": umask_077,
    "umask-000": umask_000,
    "write-fails": write_fails,
    "replace-fails": replace_fails,
    "KeyboardInterrupt": interrupt_the_replace,
}


@pytest.mark.parametrize("case", FILE_CASES.values(), ids=FILE_CASES.keys())
def test_the_job_file_has_mode_644_and_no_scratch_file_stays(tmp_path, monkeypatch, request, case):
    world = race_world(tmp_path)
    expected = case(world, monkeypatch, request)

    if expected.raises is None:
        assert world.main("install") == expected.code
    else:
        with pytest.raises(expected.raises):
            world.main("install")

    files = [path for path in world.plist_files() if path.is_file()]
    assert not [path for path in world.plist_files() if path.name.endswith(".scratch")]
    if expected.code == 0:
        assert [stat.S_IMODE(path.stat().st_mode) for path in files] == [0o644]
    else:
        assert files == []


def test_install_reports_that_no_session_is_in_the_window(tmp_path, capsys):
    world = World(tmp_path, [make_race(start=at(20, 13))])

    code = world.main("install")

    assert code == 3
    assert capsys.readouterr().err == error_line("no session starts in the next 7 days")
    assert world.launchctl.calls == []


async def no_wait(seconds: float) -> None:
    return None


def jolpica_error(status: int, body: bytes = b"") -> Callable[[int], list]:
    """A fetch that reads Jolpica through the real client, and gets this answer."""

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=body)

    return lambda year: sched.fetch_races(year, transport=httpx.MockTransport(handle), sleep=no_wait)


def network_error(year: int) -> list:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(NO_ROUTE)

    return sched.fetch_races(year, transport=httpx.MockTransport(handle), sleep=no_wait)


def second_year_fails(world: World) -> Callable[[int], list]:
    """Late December: the window reaches 2027. The first year gives a race, and the second year answers 503."""
    world.now = at(28, 9)
    world.races = [make_race(start=at(30, 13))]
    failing = jolpica_error(503)
    return lambda year: world.races if year == 2026 else failing(year)


SCHEDULE_FAILURES = {
    "HTTP-503": (lambda world: jolpica_error(503), "cannot read the schedule of 2026: HTTP 503"),
    "network": (lambda world: network_error, "cannot read the schedule of 2026: JolpicaNetworkError"),
    "bad-json": (lambda world: jolpica_error(200, b"not json"), "cannot read the schedule of 2026: DataParseError"),
    "rate-limit": (lambda world: jolpica_error(429), "cannot read the schedule of 2026: RateLimitedError"),
    "second-year": (second_year_fails, "cannot read the schedule of 2027: HTTP 503"),
}


@pytest.mark.parametrize("failure", SCHEDULE_FAILURES.values(), ids=SCHEDULE_FAILURES.keys())
def test_install_reports_that_the_schedule_cannot_be_read(tmp_path, capsys, failure):
    make_fetch, text = failure
    world = race_world(tmp_path)

    code = sched.main(["install"], replace(world.env(), fetch=make_fetch(world)))

    assert code == 4
    assert capsys.readouterr().err == error_line(text)
    assert world.launchctl.calls == []
    assert world.plist_files() == []


def test_a_keyboard_interrupt_from_fetch_reaches_the_caller(tmp_path):
    world = race_world(tmp_path)

    def interrupt(year: int) -> list:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        sched.main(["install"], replace(world.env(), fetch=interrupt))


def test_install_reads_one_season_inside_a_year_and_two_across_new_year(tmp_path):
    inside = World(tmp_path / "a", [make_race(start=at(6, 13))])
    across = World(tmp_path / "b", [make_race(start=at(30, 13))], now=at(28, 9))

    inside.main("install", "--dry-run")
    across.main("install", "--days", "7", "--dry-run")

    assert inside.fetched == [2026]
    assert across.fetched == [2026, 2027]


def many_races(count: int) -> list:
    return [
        make_race(round_number=number, fp1=at(4, 9, 30) + timedelta(hours=number)) for number in range(1, count + 1)
    ]


def test_install_refuses_more_jobs_than_the_limit(tmp_path, capsys):
    over = World(tmp_path / "a", many_races(sched.MAX_JOBS + 1))
    at_limit = World(tmp_path / "b", many_races(sched.MAX_JOBS))

    over_code = over.main("install")
    over_err = capsys.readouterr().err
    limit_code = at_limit.main("install")

    assert over_code == 2
    assert over_err == error_line("31 sessions start in the next 7 days, the limit is 30 jobs, so use a smaller --days")
    assert over.launchctl.calls == []
    assert over.plist_files() == []
    assert limit_code == 0
    assert len(rows(capsys)) == 30


def test_install_needs_the_project_python(tmp_path, capsys):
    world = race_world(tmp_path)
    (world.repo / ".venv" / "bin" / "python").unlink()

    code = world.main("install")
    err = capsys.readouterr().err
    dry_code = world.main("install", "--dry-run")

    assert code == 2
    assert err == error_line(f"no project Python at {world.repo}/.venv/bin/python, run `uv sync` in the checkout")
    assert world.launchctl.calls == []
    assert dry_code == 0


def selftest_world(tmp_path: Path) -> World:
    return World(tmp_path, now=at(6, 12, 0, 30))


def test_selftest_installs_one_job_at_a_whole_minute_ahead(tmp_path, capsys):
    world = selftest_world(tmp_path)

    code = world.main("selftest")

    plist = plistlib.loads((world.agents / f"{SELFTEST_LABEL}.plist").read_bytes())
    assert code == 0
    assert rows(capsys) == [
        {
            "action": "installed",
            "label": SELFTEST_LABEL,
            "fires_local": "2026-12-06T16:03+04:00",
            "fires_utc": "2026-12-06T12:03:00Z",
            "ends_utc": "2026-12-06T12:04:00Z",
            "out_dir": f"{world.repo}/data/live-validation/feed/selftest-20261206T1203Z",
        }
    ]
    assert plist["ProgramArguments"][6] == "2026-12-06T12:04:00"
    assert plist["ProgramArguments"][8] == SELFTEST_LABEL


@pytest.mark.parametrize(
    "option", [["--in-minutes", "1"], ["--in-minutes", "60"], ["--dry-run"]], ids=["1", "60", "dry-run"]
)
def test_selftest_records_for_60_seconds_and_takes_its_limits(tmp_path, capsys, option):
    world = selftest_world(tmp_path)

    code = world.main("selftest", *option)

    (row,) = rows(capsys)
    fire = datetime.fromisoformat(str(row["fires_utc"]).removesuffix("Z") + "+00:00")
    end = datetime.fromisoformat(str(row["ends_utc"]).removesuffix("Z") + "+00:00")
    assert code == 0
    assert list(row) == SELFTEST_KEYS
    assert (end - fire).total_seconds() == sched.SELFTEST_RECORD_S
    if option == ["--dry-run"]:
        assert row["action"] == "would-install"
        assert world.launchctl.calls == []
        assert not world.agents.exists()
    (world.repo / ".venv" / "bin" / "python").unlink()
    assert world.main("selftest", *option) == (0 if option == ["--dry-run"] else 2)


class NoFilenoStdout:
    """A stdout with a write that raises BrokenPipeError, a flush and no `fileno` attribute at all."""

    def write(self, text: str) -> int:
        raise BrokenPipeError

    def flush(self) -> None:
        return None


class FailsOnceStdout:
    """A stdout whose first write raises BrokenPipeError and that records each later write."""

    def __init__(self) -> None:
        self.failed = False
        self.later: list[str] = []

    def write(self, text: str) -> int:
        if not self.failed:
            self.failed = True
            raise BrokenPipeError
        self.later.append(text)
        return len(text)

    def flush(self) -> None:
        return None


def closed_file(tmp_path: Path) -> object:
    """A text file that the test opened and closed: its `write` and its `fileno()` raise ValueError."""
    handle = (tmp_path / "stdout.txt").open("w", encoding="utf-8")
    handle.close()
    return handle


def _ignoring_the_folder(make: Callable[[], object]) -> Callable[[Path], object]:
    return lambda tmp_path: make()


# One way to close stdout for each id. `None` is what Python gives when descriptor 1 is closed at the start.
ALL_STDOUTS: dict[str, Callable[[Path], object]] = {
    **{name: _ignoring_the_folder(make) for name, make in CLOSED_STDOUTS.items()},
    "stdout-is-None": lambda tmp_path: None,
    "no-fileno": lambda tmp_path: NoFilenoStdout(),
    "fails-once": lambda tmp_path: FailsOnceStdout(),
    "closed-file": closed_file,
}


@pytest.mark.parametrize("make_stdout", ALL_STDOUTS.values(), ids=ALL_STDOUTS.keys())
def test_install_goes_on_when_the_output_closes(tmp_path, capsys, monkeypatch, make_stdout):
    world = World(tmp_path, [abu_dhabi_weekend()])
    stdout = make_stdout(tmp_path)
    monkeypatch.setattr(sys, "stdout", stdout)

    code = world.main("install")

    shown = capsys.readouterr().err
    assert world.launchctl.verbs().count("bootstrap") == 5
    assert len(world.plist_files()) == 5
    assert shown == error_line("the output closed before all rows printed")
    assert "Traceback" not in shown
    assert code == 74
    assert getattr(stdout, "later", []) == []


def test_a_missing_stderr_keeps_stdout_to_json_rows(tmp_path, capsys, monkeypatch):
    # The round 100 is out of range, so the plan writes its one line with the count of skipped races. With no stderr that line must not reach stdout.
    world = World(tmp_path, [make_race(start=at(6, 13)), make_race(round_number=100, start=at(6, 13))])
    monkeypatch.setattr(sys, "stderr", None)

    code = world.main("install")

    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    assert len(lines) == 1
    assert [json.loads(line)["label"] for line in lines] == [LABEL]
    assert not any("schedule_feed_recorder:" in line for line in lines)
