"""The commands of the refresh script, through main with a fake launchd."""

import json
import plistlib
import stat
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
import schedule_feed_recorder as sched
import schedule_feed_refresh as refresh
from schedule_feed_fakes import (  # noqa: F401 - pytest finds the fixture by name
    CLOSED_STDOUTS,
    UID,
    World,
    at,
    make_race,
    no_real_world,
)

pytestmark = pytest.mark.usefixtures("no_real_world")

LABEL = "dev.pitwall.feed-refresh"
SELFTEST_LABEL = "dev.pitwall.feed-refresh.selftest"
RECORDER_LABEL = "dev.pitwall.feed-recorder.2026-23-race"
RUNS = ["00:00", "03:00", "06:00", "09:00", "12:00", "15:00", "18:00", "21:00"]
CRASH_TEXT = "a crash in the refresh command"
NO_HOME_TEXT = "Could not determine home directory."
NO_PYTHON = "no project Python at {repo}/.venv/bin/python, run `uv sync` in the checkout"
NO_SCHEDULER = "no scheduler at {repo}/scripts/schedule_feed_recorder.py, the checkout is incomplete"


def refresh_line(text: str) -> str:
    return f"schedule_feed_refresh: {text}\n"


def golden_row(action: str) -> dict[str, object]:
    return {"action": action, "label": LABEL, "runs_local": RUNS}


def rows(capsys: pytest.CaptureFixture[str]) -> list[dict[str, object]]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def job_file(world: World, label: str = LABEL) -> Path:
    return world.agents / f"{label}.plist"


def test_refresh_install_writes_and_loads_the_job(tmp_path, capsys):
    world = World(tmp_path)

    code = world.refresh("install")

    path = job_file(world)
    assert code == 0
    assert rows(capsys) == [golden_row("installed")]
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    assert world.host().log_dir.is_dir()
    assert world.launchctl.calls == [["print", f"gui/{UID}/{LABEL}"], ["bootstrap", f"gui/{UID}", str(path)]]
    assert plistlib.loads(path.read_bytes())["Label"] == LABEL


def test_refresh_install_dry_run_changes_nothing(tmp_path, capsys):
    world = World(tmp_path)
    (world.repo / ".venv" / "bin" / "python").unlink()
    (world.repo / "scripts" / "schedule_feed_recorder.py").unlink()

    code = world.refresh("install", "--dry-run")

    assert code == 0
    assert rows(capsys) == [golden_row("would-install")]
    assert world.launchctl.calls == []
    assert not world.agents.exists()
    assert not (world.repo / "data").exists()


def check_unchanged(world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert world.refresh("install") == 0
    first = job_file(world).read_bytes()
    capsys.readouterr()
    world.launchctl.calls.clear()

    assert world.refresh("install") == 0

    assert rows(capsys) == [golden_row("unchanged")]
    assert world.launchctl.verbs() == ["print"]
    assert job_file(world).read_bytes() == first


def check_replaced(world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Another checkout installed the job, so the file holds the bytes of that checkout."""
    other = World(tmp_path / "other")
    other.agents, other.launchctl = world.agents, world.launchctl
    assert other.refresh("install") == 0
    other_bytes = job_file(world).read_bytes()
    capsys.readouterr()
    world.launchctl.calls.clear()

    assert world.refresh("install") == 0

    verbs = world.launchctl.verbs()
    assert rows(capsys) == [golden_row("installed")]
    assert verbs.index("bootout") < verbs.index("bootstrap")
    assert job_file(world).read_bytes() != other_bytes
    assert str(world.repo) in str(plistlib.loads(job_file(world).read_bytes())["WorkingDirectory"])


def check_kept_running(world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    world.launchctl.states[LABEL] = "running"

    assert world.refresh("install") == 0

    assert rows(capsys) == [golden_row("kept-running")]
    assert world.launchctl.verbs() == ["print"]
    assert world.plist_files() == []


SECOND_RUNS = {"unchanged": check_unchanged, "replaced": check_replaced, "kept-running": check_kept_running}


@pytest.mark.parametrize("check", SECOND_RUNS.values(), ids=SECOND_RUNS.keys())
def test_refresh_install_keeps_replaces_or_leaves_the_job(tmp_path, capsys, check):
    check(World(tmp_path / "a"), tmp_path, capsys)


@pytest.mark.parametrize("gone", ["python", "scheduler"])
def test_refresh_install_needs_the_project_python_and_the_scheduler(tmp_path, capsys, gone):
    world = World(tmp_path)
    path = {
        "python": world.repo / ".venv" / "bin" / "python",
        "scheduler": world.repo / "scripts" / "schedule_feed_recorder.py",
    }[gone]
    text = {"python": NO_PYTHON, "scheduler": NO_SCHEDULER}[gone].format(repo=world.repo)
    path.unlink()

    code = world.refresh("install")

    assert code == 2
    assert capsys.readouterr().err == refresh_line(text)
    assert world.launchctl.calls == []
    assert not world.agents.exists()


def test_refresh_install_names_the_python_when_both_are_missing(tmp_path, capsys):
    world = World(tmp_path)
    (world.repo / ".venv" / "bin" / "python").unlink()
    (world.repo / "scripts" / "schedule_feed_recorder.py").unlink()

    code = world.refresh("install")

    assert code == 2
    assert capsys.readouterr().err == refresh_line(NO_PYTHON.format(repo=world.repo))


@pytest.mark.parametrize("failure", ["refused", "KeyboardInterrupt"])
def test_refresh_install_leaves_no_file_when_launchd_refuses_the_job(tmp_path, capsys, failure):
    world = World(tmp_path)
    if failure == "refused":
        world.launchctl.refuse["bootstrap"] = (5, "Bootstrap failed: 5: Input/output error")
        code = world.refresh("install")
        assert code == 1
        assert capsys.readouterr().err == refresh_line(
            f"launchctl bootstrap gui/{UID} {job_file(world)} failed (5): Bootstrap failed: 5: Input/output error"
        )
    else:
        world.launchctl.raises["bootstrap"] = KeyboardInterrupt()
        with pytest.raises(KeyboardInterrupt):
            world.refresh("install")

    assert world.plist_files() == []


def test_refresh_install_stores_nothing_for_a_path_a_property_list_cannot_hold(tmp_path, capsys):
    world = World(tmp_path)
    bad_host = sched.Host(repo=world.repo / "bad\0folder", agents_dir=world.agents, uid=UID)

    code = refresh.main(["install"], world.env(bad_host))

    assert code == 1
    assert capsys.readouterr().err.startswith(f"schedule_feed_refresh: {LABEL} cannot be stored in a property list: ")
    assert world.launchctl.calls == []
    assert not world.agents.exists()


def load_selftest_job(world: World) -> None:
    """Give the fake launchd a selftest job and a file for it, as an earlier `selftest` that failed to delete leaves."""
    job_file(world, SELFTEST_LABEL).write_bytes(plistlib.dumps({"Label": SELFTEST_LABEL}))
    world.launchctl.states[SELFTEST_LABEL] = "idle"


def check_removed(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    assert world.refresh("install") == 0
    assert world.main("install") == 0
    load_selftest_job(world)
    recorder_file = world.agents / f"{RECORDER_LABEL}.plist"
    capsys.readouterr()
    world.launchctl.calls.clear()

    assert world.refresh("uninstall") == 0

    assert rows(capsys) == [{"action": "removed", "label": LABEL}, {"action": "removed", "label": SELFTEST_LABEL}]
    assert world.plist_files() == [recorder_file]
    assert world.launchctl.states == {RECORDER_LABEL: "idle"}


def check_absent(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    assert world.refresh("uninstall") == 0

    assert rows(capsys) == [{"action": "absent", "label": LABEL}, {"action": "absent", "label": SELFTEST_LABEL}]
    assert world.launchctl.verbs() == ["print", "print"]


def check_would_remove(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    assert world.refresh("install") == 0
    load_selftest_job(world)
    before = world.plist_files()
    capsys.readouterr()
    world.launchctl.calls.clear()

    assert world.refresh("uninstall", "--dry-run") == 0

    assert [row["action"] for row in rows(capsys)] == ["would-remove", "would-remove"]
    assert world.launchctl.calls == []
    assert world.plist_files() == before


def check_unload_fails(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    assert world.refresh("install") == 0
    load_selftest_job(world)
    world.launchctl.stuck.add(LABEL)
    capsys.readouterr()

    code = world.refresh("uninstall")

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == refresh_line(f"{LABEL}: launchd still holds {LABEL} after the bootout")
    assert [json.loads(line) for line in captured.out.splitlines()] == [{"action": "removed", "label": SELFTEST_LABEL}]
    assert world.plist_files() == [job_file(world)]


def check_selftest_only(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.launchctl.states[SELFTEST_LABEL] = "idle"

    assert world.refresh("uninstall") == 0

    assert rows(capsys) == [{"action": "absent", "label": LABEL}, {"action": "removed", "label": SELFTEST_LABEL}]
    assert world.launchctl.states == {}


UNINSTALLS = {
    "removed": check_removed,
    "absent": check_absent,
    "would-remove": check_would_remove,
    "unload-fails": check_unload_fails,
    "selftest-only": check_selftest_only,
}


@pytest.mark.parametrize("check", UNINSTALLS.values(), ids=UNINSTALLS.keys())
def test_refresh_uninstall_removes_both_labels_and_only_them(tmp_path, capsys, check):
    check(World(tmp_path, [make_race(start=at(6, 13))]), capsys)


def raising(error: BaseException) -> Callable[[object], object]:
    def launchctl(args: object) -> object:
        raise error

    return launchctl


MAPPED_ERRORS = {
    "ScheduleError-1": (sched.ScheduleError("a job was refused"), 1),
    "RuntimeError-70": (RuntimeError(CRASH_TEXT), 70),
    "KeyboardInterrupt": (KeyboardInterrupt(), None),
    "SystemExit": (SystemExit(3), None),
}


@pytest.mark.parametrize("case", MAPPED_ERRORS.values(), ids=MAPPED_ERRORS.keys())
def test_the_refresh_main_maps_each_error_class_to_its_exit_code(tmp_path, capsys, case):
    error, code = case
    world = World(tmp_path)
    env = replace(world.env(), launchctl=raising(error))

    if code is None:
        with pytest.raises(type(error)):
            refresh.main(["install"], env)
        captured = capsys.readouterr()
        assert (captured.out, captured.err) == ("", "")
        return
    result = refresh.main(["install"], env)

    shown = capsys.readouterr().err
    assert result == code
    if code == 70:
        assert "Traceback" in shown
        assert f"RuntimeError: {CRASH_TEXT}" in shown
    else:
        assert shown == refresh_line(str(error))


CLOSED = {**CLOSED_STDOUTS, "stdout-is-None": lambda: None}


@pytest.mark.parametrize("make_stdout", CLOSED.values(), ids=CLOSED.keys())
def test_the_refresh_output_closing_gives_exit_74_and_the_work_goes_on(tmp_path, capsys, monkeypatch, make_stdout):
    world = World(tmp_path)
    monkeypatch.setattr(sys, "stdout", make_stdout())

    code = world.refresh("install")

    assert code == 74
    assert world.launchctl.verbs().count("bootstrap") == 1
    assert capsys.readouterr().err == refresh_line("the output closed before all rows printed")


BAD_ARGUMENTS = {
    "no-command": [],
    "unknown-command": ["frobnicate"],
    "unknown-option": ["install", "--frobnicate"],
    "days-option": ["install", "--days", "3"],
}


@pytest.mark.parametrize("argv", BAD_ARGUMENTS.values(), ids=BAD_ARGUMENTS.keys())
def test_a_bad_refresh_argument_exits_2_with_usage_and_no_traceback(tmp_path, capsys, argv):
    world = World(tmp_path)

    with pytest.raises(SystemExit) as refused:
        refresh.main(argv, world.env())

    captured = capsys.readouterr()
    assert refused.value.code == 2
    assert "usage:" in captured.err
    assert "schedule_feed_refresh.py: error:" in captured.err
    assert "Traceback" not in captured.err
    assert captured.out == ""
    assert world.launchctl.calls == []


def test_a_system_that_is_not_macos_exits_2_before_any_other_act(monkeypatch, capsys):
    def fail_real_env() -> sched.Env:
        pytest.fail("the real environment was built on a system that is not macOS")

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sched, "real_env", fail_real_env)

    code = refresh.main(["install"])

    assert code == 2
    assert capsys.readouterr().err == refresh_line("launchd is a macOS service, this system is not macOS")


def test_a_missing_home_folder_exits_2(monkeypatch, capsys):
    def no_home() -> Path:
        raise RuntimeError(NO_HOME_TEXT)

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(Path, "home", no_home)

    code = refresh.main(["install"])

    assert code == 2
    assert capsys.readouterr().err == refresh_line("the home folder is unknown")


def test_the_docstring_and_the_help_hold_the_refresh_exit_codes(tmp_path, capsys):
    with pytest.raises(SystemExit) as helped:
        refresh.main(["--help"], World(tmp_path).env())

    shown = capsys.readouterr().out
    assert helped.value.code == 0
    assert refresh.EXIT_CODES_TEXT in (refresh.__doc__ or "")
    assert refresh.EXIT_CODES_TEXT in shown
    assert all(command in shown for command in ("install", "uninstall"))
