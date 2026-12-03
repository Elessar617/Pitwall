"""Behavior tests for how the launchd scheduler fails and what it leaves alone: all on the fake Mac."""

import json
import plistlib
import stat
import tempfile
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import schedule_live_probe as slp
from test_schedule_live_probe import (
    FP1,
    FP1_LABEL,
    NOW,
    RACE,
    RACE_LABEL,
    FakeLaunchctl,
    World,
    rows,
    session,
    verbs,
)

from pitwall.openf1.models import Session


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def stderr_lines(capsys: pytest.CaptureFixture[str]) -> list[str]:
    return capsys.readouterr().err.splitlines()


# --- install: one bad job installs nothing ---------------------------------------


def test_install_serializes_every_job_before_it_installs_any(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    build = slp.build_plist

    def poisoned(job: slp.Job, host: slp.Host, tz: Any = None) -> dict[str, Any]:
        plist = build(job, host, tz)
        if job.label == RACE_LABEL:
            plist["ProgramArguments"].append("Race\ud800")
        return plist

    monkeypatch.setattr(slp, "build_plist", poisoned)

    code = world.run("install")

    err = capsys.readouterr()
    assert code == 1
    assert RACE_LABEL in err.err
    assert "Traceback" not in err.err
    assert err.out == ""
    assert world.plists() == []
    assert world.launchctl.calls == []


# --- install: skipped sessions ------------------------------------------------------


def test_install_names_each_session_skipped_for_implausible_times(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    flat = Session(
        session_key=11500, meeting_key=1, session_name="Flat", date_start=FP1.date_start, date_end=FP1.date_start
    )
    huge = Session(
        session_key=11501,
        meeting_key=1,
        session_name="Huge",
        date_start=FP1.date_start,
        date_end=FP1.date_start + timedelta(days=2),
    )
    world.sessions = {2026: [flat, FP1, huge]}

    code = world.run("install")

    skipped = [line for line in stderr_lines(capsys) if "implausible" in line]
    assert code == 0
    assert len(skipped) == 2
    assert "11500" in skipped[0]
    assert "11501" in skipped[1]
    assert world.plists() == [f"{FP1_LABEL}.plist"]


# --- install: a job that launchd is running now -----------------------------------


def test_install_leaves_a_running_job_alone(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    world = World(tmp_path, FakeLaunchctl(running=[FP1_LABEL]))
    world.host.agents_dir.mkdir()
    sentinel = world.host.plist_path(FP1_LABEL)
    sentinel.write_bytes(plistlib.dumps({"Label": FP1_LABEL, "marker": "old"}))

    code = world.run("install")

    assert code == 0
    assert [(row["action"], row["label"]) for row in rows(capsys)] == [
        ("kept-running", FP1_LABEL),
        ("installed", RACE_LABEL),
    ]
    assert plistlib.loads(sentinel.read_bytes())["marker"] == "old"
    assert "bootout" not in verbs(world.launchctl)
    assert world.launchctl.running == {FP1_LABEL}
    assert world.launchctl.loaded == {FP1_LABEL, RACE_LABEL}


def test_install_still_replaces_a_job_that_is_loaded_and_idle(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world = World(tmp_path, FakeLaunchctl(loaded=[FP1_LABEL]))
    world.sessions = {2026: [FP1]}

    world.run("install")

    assert [row["action"] for row in rows(capsys)] == ["installed"]
    assert "bootout" in verbs(world.launchctl)


# --- install: the scratch file ----------------------------------------------------


def test_install_writes_the_job_file_private_to_the_user(world: World) -> None:
    world.sessions = {2026: [FP1]}

    world.run("install")

    assert stat.S_IMODE(world.host.plist_path(FP1_LABEL).stat().st_mode) == 0o600


def test_install_job_asks_for_a_random_exclusive_scratch_file_beside_the_job(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[dict[str, Any]] = []
    real = tempfile.NamedTemporaryFile

    def spy(*args: Any, **options: Any) -> Any:
        seen.append(options)
        return real(*args, **options)

    monkeypatch.setattr(slp.tempfile, "NamedTemporaryFile", spy)

    slp.install_job(world.env, slp.session_job(FP1, "free"))

    assert seen == [{"dir": world.host.agents_dir, "prefix": f"{FP1_LABEL}.", "suffix": ".scratch", "delete": False}]


def test_install_job_removes_the_scratch_file_when_the_replace_fails(world: World) -> None:
    world.host.plist_path(FP1_LABEL).mkdir(parents=True)

    with pytest.raises(OSError):
        slp.install_job(world.env, slp.session_job(FP1, "free"))

    assert [path.name for path in world.host.agents_dir.glob("*.scratch")] == []
    assert world.launchctl.loaded == set()


class FullDisk:
    """A scratch file that exists on disk but refuses every write."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.name = inner.name

    def __enter__(self) -> "FullDisk":
        self.inner.__enter__()
        return self

    def __exit__(self, *exc: object) -> Any:
        return self.inner.__exit__(*exc)

    def write(self, data: bytes) -> int:
        raise OSError("disk full")  # noqa: TRY003 - the test matches this text


def test_install_job_removes_the_scratch_file_when_the_write_fails(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tempfile.NamedTemporaryFile
    monkeypatch.setattr(slp.tempfile, "NamedTemporaryFile", lambda **options: FullDisk(real(**options)))

    with pytest.raises(OSError, match="disk full"):
        slp.install_job(world.env, slp.session_job(FP1, "free"))

    assert [path.name for path in world.host.agents_dir.glob("*.scratch")] == []


# --- uninstall: order, failures, absent labels -------------------------------------


def test_uninstall_unloads_the_job_before_it_deletes_the_file(world: World) -> None:
    world.run("install")

    world.run("uninstall")

    assert world.launchctl.files_at_bootout == [True, True]


def test_uninstall_keeps_the_file_of_a_job_that_will_not_unload(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world = World(tmp_path, FakeLaunchctl(failing_bootout=[FP1_LABEL]))
    world.run("install")
    capsys.readouterr()

    code = world.run("uninstall", FP1_LABEL)

    assert code == 1
    assert world.plists() == [f"{FP1_LABEL}.plist", f"{RACE_LABEL}.plist"]
    assert slp.installed_labels(world.host) == [FP1_LABEL, RACE_LABEL]


def test_uninstall_goes_on_past_a_failed_label_and_exits_with_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world = World(tmp_path, FakeLaunchctl(failing_bootout=[FP1_LABEL]))
    world.run("install")
    capsys.readouterr()

    code = world.run("uninstall")

    out = capsys.readouterr()
    assert code == 1
    assert FP1_LABEL in out.err
    assert "launchctl bootout" in out.err
    assert [(row["action"], row["label"]) for row in map(json.loads, out.out.splitlines())] == [("removed", RACE_LABEL)]
    assert world.plists() == [f"{FP1_LABEL}.plist"]


def test_uninstall_reports_a_named_label_with_no_file_and_no_job_as_absent(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    code = world.run("uninstall", FP1_LABEL)

    assert code == 0
    assert [(row["action"], row["label"]) for row in rows(capsys)] == [("absent", FP1_LABEL)]


def test_uninstall_still_reports_removed_for_a_job_that_has_only_a_file(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.sessions = {2026: [FP1]}
    world.run("install")
    world.launchctl.loaded.clear()
    capsys.readouterr()

    world.run("uninstall", FP1_LABEL)

    assert [row["action"] for row in rows(capsys)] == ["removed"]


# --- status: unreadable and unrunnable jobs ----------------------------------------


def test_status_marks_a_property_list_it_cannot_read_and_lists_the_others(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.run("install")
    world.host.plist_path(FP1_LABEL).write_bytes(b"not a property list")
    capsys.readouterr()

    code = world.run("status")

    listed = rows(capsys)
    assert code == 1
    assert listed[0] == {"label": FP1_LABEL, "error": "unreadable property list"}
    assert (listed[1]["label"], listed[1]["title"]) == (RACE_LABEL, "Race")


@pytest.mark.parametrize(
    "content",
    [
        {"Label": "x"},
        {"ProgramArguments": ["a", "b"]},
        {"ProgramArguments": ["a", "b"], "StartCalendarInterval": {"Month": 1}},
        {"ProgramArguments": [], "StartCalendarInterval": {"Month": 1, "Day": 1, "Hour": 1, "Minute": 1}},
        {"ProgramArguments": "text", "StartCalendarInterval": "text"},
        ["a", "list"],
    ],
)
def test_status_marks_a_property_list_that_lacks_the_expected_keys(
    world: World, capsys: pytest.CaptureFixture[str], content: Any
) -> None:
    world.host.agents_dir.mkdir()
    world.host.plist_path(FP1_LABEL).write_bytes(plistlib.dumps(content))

    code = world.run("status")

    assert code == 1
    assert rows(capsys) == [{"label": FP1_LABEL, "error": "unreadable property list"}]


def test_status_says_a_job_is_not_runnable_when_its_python_is_gone(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.sessions = {2026: [FP1]}
    world.run("install")
    world.host.python.unlink()
    capsys.readouterr()

    code = world.run("status")

    assert code == 0
    assert [row["runnable"] for row in rows(capsys)] == [False]


def test_status_says_a_job_is_not_runnable_when_its_script_is_gone(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.sessions = {2026: [FP1]}
    world.run("install")
    world.host.script.unlink()
    capsys.readouterr()

    world.run("status")

    assert [row["runnable"] for row in rows(capsys)] == [False]


# --- main: a crash has its own exit code -------------------------------------------


def test_a_crash_inside_a_command_prints_the_traceback_and_exits_with_seventy(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.fetch_error = RuntimeError("kaboom")

    code = world.run("install")

    err = capsys.readouterr().err
    assert code == slp.EXIT_INTERNAL == 70
    assert "Traceback" in err
    assert "RuntimeError: kaboom" in err


def test_a_documented_failure_keeps_its_own_exit_code(world: World) -> None:
    world.fetch_error = slp.FetchError("refused")

    assert world.run("install") == 4


def test_install_still_installs_a_good_session_beside_an_implausible_one(world: World) -> None:
    other = session(11500, "Odd", NOW + timedelta(hours=3), hours=0)
    world.sessions = {2026: [other, RACE]}

    code = world.run("install")

    assert code == 0
    assert world.plists() == [f"{RACE_LABEL}.plist"]
