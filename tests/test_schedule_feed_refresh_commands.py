"""The commands of the refresh script, through main with a fake launchd."""

import json
import os
import plistlib
import re
import shutil
import signal
import stat
import sys
import tracemalloc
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


STATUS_KEYS = ["label", "loaded", "runs_local", "runnable", "err_log"]
UNREADABLE_ROW = {"label": LABEL, "error": "unreadable property list"}


def status_row(world: World, *, loaded: bool = True, runnable: bool = True) -> dict[str, object]:
    err_log = f"{world.repo}/data/live-validation/feed/logs/dev.pitwall.feed-refresh.err.log"
    return {"label": LABEL, "loaded": loaded, "runs_local": RUNS, "runnable": runnable, "err_log": err_log}


def installed_world(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> World:
    """A world after one `install`: the refresh job is loaded and idle, and the fake has no call left."""
    world = World(tmp_path)
    assert world.refresh("install") == 0
    capsys.readouterr()
    world.launchctl.calls.clear()
    return world


def rewrite_plist(world: World, change: Callable[[dict], None]) -> None:
    path = job_file(world)
    plist = plistlib.loads(path.read_bytes())
    change(plist)
    path.write_bytes(plistlib.dumps(plist))


def test_refresh_status_shows_one_row_for_the_installed_job(tmp_path, capsys):
    world = installed_world(tmp_path, capsys)

    loaded_code = world.refresh("status")
    loaded = rows(capsys)
    del world.launchctl.states[LABEL]
    unloaded_code = world.refresh("status")
    unloaded = rows(capsys)

    assert (loaded_code, unloaded_code) == (0, 1)
    assert loaded == [status_row(world)]
    assert list(loaded[0]) == STATUS_KEYS
    assert unloaded == [status_row(world, loaded=False)]


NOT_INSTALLED_ROW = {"label": LABEL, "error": "not installed"}


def test_refresh_status_prints_the_not_installed_row_and_exits_1_with_no_job_file(tmp_path, capsys):
    empty = World(tmp_path / "empty")
    other = World(tmp_path / "other")
    other.agents.mkdir()
    (other.agents / f"{RECORDER_LABEL}.plist").write_bytes(plistlib.dumps({"Label": RECORDER_LABEL}))

    results = []
    for world in (empty, other):
        code = world.refresh("status")
        captured = capsys.readouterr()
        results.append((code, [json.loads(line) for line in captured.out.splitlines()], captured.err))

    assert results == [(1, [NOT_INSTALLED_ROW], ""), (1, [NOT_INSTALLED_ROW], "")]
    assert empty.launchctl.calls == []
    assert other.launchctl.calls == []


def test_refresh_status_exits_1_when_launchd_does_not_hold_the_job(tmp_path, capsys):
    world = installed_world(tmp_path, capsys)
    world.launchctl.states.clear()

    code = world.refresh("status")

    assert code == 1
    assert rows(capsys) == [status_row(world, loaded=False)]


REFRESH_EXIT = (
    "0 done, 1 launchd refused a job or a job file could not be stored or deleted or `status` found no job or a bad job, "
    "2 usage, 70 internal error, 74 the output closed before all rows printed"
)


def test_the_refresh_exit_text_names_a_missing_job():
    assert refresh.EXIT_CODES_TEXT == REFRESH_EXIT


@pytest.mark.parametrize("gone", ["python", "scheduler"])
def test_refresh_status_says_the_job_is_not_runnable_when_its_python_or_the_scheduler_is_gone(tmp_path, capsys, gone):
    world = installed_world(tmp_path, capsys)
    names = {
        "python": world.repo / ".venv" / "bin" / "python",
        "scheduler": world.repo / "scripts" / "schedule_feed_recorder.py",
    }
    names[gone].unlink()

    code = world.refresh("status")

    assert code == 1
    assert rows(capsys) == [status_row(world, runnable=False)]


def break_python_folder(world: World) -> None:
    python = world.repo / ".venv" / "bin" / "python"
    python.unlink()
    python.mkdir()


def break_python_mode(world: World) -> None:
    (world.repo / ".venv" / "bin" / "python").chmod(0o644)


def break_scheduler_folder(world: World) -> None:
    scheduler = world.repo / "scripts" / "schedule_feed_recorder.py"
    scheduler.unlink()
    scheduler.mkdir()


# One fact that launchd cannot start the job for each id. `status` exits 1 for `runnable` false.
UNSTARTABLE = {
    "python-is-a-folder": break_python_folder,
    "python-has-no-execute-bit": break_python_mode,
    "scheduler-is-a-folder": break_scheduler_folder,
}


@pytest.mark.parametrize("breaker", UNSTARTABLE.values(), ids=UNSTARTABLE.keys())
def test_refresh_status_marks_the_job_not_runnable_when_launchd_cannot_start_its_program(tmp_path, capsys, breaker):
    world = installed_world(tmp_path, capsys)
    breaker(world)

    code = world.refresh("status")

    assert code == 1
    assert rows(capsys) == [status_row(world, runnable=False)]


def test_refresh_status_marks_the_job_not_runnable_and_exits_1_when_the_log_folder_is_gone(tmp_path, capsys):
    world = installed_world(tmp_path, capsys)
    shutil.rmtree(world.host().log_dir)

    gone_code = world.refresh("status")
    gone = rows(capsys)
    install_code = world.refresh("install")
    installed = rows(capsys)
    again_code = world.refresh("status")
    again = rows(capsys)

    assert (gone_code, gone) == (1, [status_row(world, runnable=False)])
    assert (install_code, installed) == (0, [golden_row("installed")])
    assert world.host().log_dir.is_dir()
    assert (again_code, again) == (0, [status_row(world)])


def break_garbage(world: World) -> None:
    job_file(world).write_bytes(b"this is not a property list")


def break_missing_key(world: World) -> None:
    rewrite_plist(world, lambda plist: plist.pop("StartCalendarInterval"))


def break_short_program(world: World) -> None:
    rewrite_plist(world, lambda plist: plist.update(ProgramArguments=plist["ProgramArguments"][:6]))


def break_program_type(world: World) -> None:
    rewrite_plist(world, lambda plist: plist.update(ProgramArguments="not a list of arguments"))


def break_python_type(world: World) -> None:
    def change(plist: dict) -> None:
        plist["ProgramArguments"][2] = b"/not/text"

    rewrite_plist(world, change)


def break_log_type(world: World) -> None:
    rewrite_plist(world, lambda plist: plist.update(StandardErrorPath=b"/not/text"))


def break_entry(key: str, value: object) -> Callable[[World], None]:
    """A breaker that puts a bad value in one field of the first calendar entry."""
    return lambda world: rewrite_plist(world, lambda plist: plist["StartCalendarInterval"][0].update({key: value}))


def break_dict_in_place_of_list(world: World) -> None:
    rewrite_plist(world, lambda plist: plist.update(StartCalendarInterval={"Hour": 0, "Minute": 0}))


def break_list_of_7(world: World) -> None:
    rewrite_plist(world, lambda plist: plist["StartCalendarInterval"].pop())


def binary_plist_of_nested_arrays(depth: int) -> bytes:
    """A binary property list of `depth` arrays, each holding the next. `plistlib.dumps` cannot write it."""
    ref_size = 2  # The depth is below 65536, so two bytes hold an object number and an offset.
    body = b"bplist00"
    offsets = []
    for number in range(1, depth):
        offsets.append(len(body))
        body += bytes([0xA1]) + number.to_bytes(ref_size, "big")
    offsets.append(len(body))
    body += bytes([0xA0])
    table = b"".join(offset.to_bytes(ref_size, "big") for offset in offsets)
    trailer = (
        bytes(6) + bytes([ref_size, ref_size]) + depth.to_bytes(8, "big") + bytes(8) + len(body).to_bytes(8, "big")
    )
    return body + table + trailer


def break_deep_nesting(world: World) -> None:
    job_file(world).write_bytes(binary_plist_of_nested_arrays(5000))


BREAKERS = {
    "garbage": break_garbage,
    "missing-key": break_missing_key,
    "short-program": break_short_program,
    "program-not-a-list": break_program_type,
    "python-not-text": break_python_type,
    "log-not-text": break_log_type,
    "hour-is-a-bool": break_entry("Hour", True),
    "hour-above-range": break_entry("Hour", 24),
    "minute-above-range": break_entry("Minute", 60),
    "dict-in-place-of-list": break_dict_in_place_of_list,
    "list-of-7": break_list_of_7,
    "deep-binary-nesting": break_deep_nesting,
}


@pytest.mark.parametrize("breaker", BREAKERS.values(), ids=BREAKERS.keys())
def test_refresh_status_marks_a_bad_job_file(tmp_path, capsys, breaker):
    world = installed_world(tmp_path, capsys)
    breaker(world)

    code = world.refresh("status")

    assert code == 1
    assert rows(capsys) == [UNREADABLE_ROW]


MAX_BYTES = 64 * 1024
BIG_BYTES = 32 * 1024 * 1024
MEMORY_LIMIT = (
    1024 * 1024
)  # A reader that holds the whole big file peaks at 32 MiB or more, so the limit separates the two.


def make_job_file_of_size(world: World, size: int) -> None:
    """Make the job file valid with one extra text key, so that it has exactly `size` bytes."""
    plist = plistlib.loads(job_file(world).read_bytes())
    plist["Pad"] = ""
    base = len(plistlib.dumps(plist))
    plist["Pad"] = "x" * (size - base)
    job_file(world).write_bytes(plistlib.dumps(plist))
    assert job_file(world).stat().st_size == size


SIZED_FILES = {
    "exactly-64-KiB": (MAX_BYTES, True),
    "64-KiB-plus-1": (MAX_BYTES + 1, False),
    "peak-memory": (BIG_BYTES, False),
}


@pytest.mark.parametrize(("size", "is_read"), SIZED_FILES.values(), ids=SIZED_FILES.keys())
def test_refresh_status_reads_at_most_64_kib_of_a_job_file(tmp_path, capsys, size, is_read):
    world = installed_world(tmp_path, capsys)
    make_job_file_of_size(world, size)

    tracemalloc.start()
    try:
        code = world.refresh("status")
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert peak < MEMORY_LIMIT
    assert (code, rows(capsys)) == ((0, [status_row(world)]) if is_read else (1, [UNREADABLE_ROW]))


FIFO_WAIT_LIMIT_S = 5  # The timer stops a status run that waits on a FIFO. A run with no wait ends in far less time.


def test_refresh_status_does_not_wait_on_a_job_file_that_is_a_fifo(tmp_path, capsys):
    world = installed_world(tmp_path, capsys)
    job_file(world).unlink()
    os.mkfifo(job_file(world))

    def on_timer(signum, frame):
        # pytest.fail raises a BaseException, so the command runner does not catch it.
        pytest.fail("status waited on a FIFO")

    old_handler = signal.signal(signal.SIGALRM, on_timer)
    signal.alarm(FIFO_WAIT_LIMIT_S)
    try:
        code = world.refresh("status")
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old_handler)

    assert code == 1
    assert rows(capsys) == [UNREADABLE_ROW]


def test_refresh_status_gives_an_error_row_for_a_fifo_that_holds_a_whole_job_file(tmp_path, capsys):
    world = installed_world(tmp_path, capsys)
    whole_job_file = job_file(world).read_bytes()
    job_file(world).unlink()
    os.mkfifo(job_file(world))
    # An O_RDWR descriptor that does not wait holds the FIFO open, so the bytes stay in the pipe for the reader.
    held = os.open(job_file(world), os.O_RDWR | os.O_NONBLOCK)
    try:
        os.write(held, whole_job_file)
        code = world.refresh("status")
    finally:
        os.close(held)

    assert code == 1
    assert rows(capsys) == [UNREADABLE_ROW]


@pytest.mark.parametrize("failure", ["error", "KeyboardInterrupt"])
def test_refresh_status_marks_a_job_whose_launchd_state_cannot_be_read(tmp_path, capsys, failure):
    world = installed_world(tmp_path, capsys)
    if failure == "error":
        world.launchctl.refuse_print_of[LABEL] = (5, "Operation not permitted")
        code = world.refresh("status")
        assert code == 1
        assert rows(capsys) == [
            {"label": LABEL, "error": f"cannot read the state of {LABEL} from launchd (5): Operation not permitted"}
        ]
    else:
        world.launchctl.raises["print"] = KeyboardInterrupt()
        with pytest.raises(KeyboardInterrupt):
            world.refresh("status")


def test_the_refresh_help_names_the_status_command(tmp_path, capsys):
    with pytest.raises(SystemExit):
        refresh.main(["--help"], World(tmp_path).env())

    # The epilog names `status` too, so the test reads the line of the command list.
    assert re.search(r"^\s+status\s+show the refresh job$", capsys.readouterr().out, re.MULTILINE)


# One value of the job file that is not an absolute path. The two program paths exist from the current folder.
RELATIVE_PATHS = {
    "err-log-empty": ("StandardErrorPath", None, ""),
    "err-log-relative": ("StandardErrorPath", None, "x.log"),
    "python-relative": ("ProgramArguments", 2, ".venv/bin/python"),
    "scheduler-relative": ("ProgramArguments", 4, "scripts/schedule_feed_recorder.py"),
}


@pytest.mark.parametrize(("key", "index", "value"), RELATIVE_PATHS.values(), ids=RELATIVE_PATHS.keys())
def test_refresh_status_marks_a_job_not_runnable_when_a_path_is_not_absolute(
    tmp_path, capsys, monkeypatch, key, index, value
):
    world = installed_world(tmp_path, capsys)

    def edit(plist: dict) -> None:
        if index is None:
            plist[key] = value
        else:
            plist[key][index] = value

    rewrite_plist(world, edit)
    monkeypatch.chdir(world.repo)

    code = world.refresh("status")

    expected = status_row(world, runnable=False)
    if key == "StandardErrorPath":
        expected["err_log"] = value
    assert code == 1
    assert rows(capsys) == [expected]
