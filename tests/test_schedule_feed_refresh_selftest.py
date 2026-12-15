"""The selftest command of the refresh script, through main with a fake launchd."""

import errno
import json
import plistlib
import re
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
import schedule_feed_recorder as sched
import schedule_feed_refresh as refresh
from schedule_feed_fakes import (  # noqa: F401 - pytest finds the fixture by name
    UID,
    World,
    no_real_world,
)

pytestmark = pytest.mark.usefixtures("no_real_world")

LABEL = "dev.pitwall.feed-refresh.selftest"
KEYS = [
    "Label",
    "ProgramArguments",
    "RunAtLoad",
    "LaunchOnlyOnce",
    "WorkingDirectory",
    "StandardOutPath",
    "StandardErrorPath",
    "KeepAlive",
]
LOGS = "data/live-validation/feed/logs/dev.pitwall.feed-refresh.selftest"
NO_PYTHON = "no project Python at {repo}/.venv/bin/python, run `uv sync` in the checkout"
NO_SCHEDULER = "no scheduler at {repo}/scripts/schedule_feed_recorder.py, the checkout is incomplete"
REPAIR = "repair the cause and run `uv run python scripts/schedule_feed_refresh.py uninstall`"


def cannot_delete(error: str, path: Path) -> str:
    """The line E9 of the SPEC, with the text of the OSError and the path of the job file."""
    return f"schedule_feed_refresh: cannot delete the file of {LABEL}: {error}, the file is {path}, {REPAIR}\n"


def cannot_remove(error: str, path: Path) -> str:
    """The line E8 of the SPEC, with the text of the OSError and the path of the job file."""
    return f"schedule_feed_refresh: cannot remove the old job of {LABEL}: {error}, the file is {path}, {REPAIR}\n"


def unlink_error_text(path: Path) -> str:
    """The text of the OSError that the failing call of the command raises. The test runs the same call again."""
    with pytest.raises(OSError) as raised:
        path.unlink(missing_ok=True)
    return str(raised.value)


def golden_row(world: World, action: str, minutes: int = 2) -> dict[str, object]:
    return {
        "action": action,
        "label": LABEL,
        "in_minutes": minutes,
        "out_log": f"{world.repo}/{LOGS}.out.log",
        "err_log": f"{world.repo}/{LOGS}.err.log",
    }


def rows(capsys: pytest.CaptureFixture[str]) -> list[dict[str, object]]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def host_of(repo: str) -> sched.Host:
    return sched.Host(repo=Path(repo), agents_dir=Path("/agents"), uid=UID)


def test_the_refresh_selftest_property_list_has_exactly_these_keys_and_values():
    plist = refresh.build_selftest_plist(host_of("/r"), 2)

    assert list(plist) == KEYS
    assert plist == {
        "Label": LABEL,
        "ProgramArguments": [
            sched.CAFFEINATE,
            "-is",
            "/r/.venv/bin/python",
            "-I",
            "/r/scripts/schedule_feed_recorder.py",
            "selftest",
            "--in-minutes",
            "2",
        ],
        "RunAtLoad": True,
        "LaunchOnlyOnce": True,
        "WorkingDirectory": "/r",
        "StandardOutPath": f"/r/{LOGS}.out.log",
        "StandardErrorPath": f"/r/{LOGS}.err.log",
        "KeepAlive": False,
    }
    assert "StartCalendarInterval" not in plist
    assert plistlib.loads(plistlib.dumps(plist)) == plist


@pytest.mark.parametrize("minutes", [1, 2, 60])
def test_the_refresh_selftest_program_runs_the_scheduler_selftest_with_the_minutes(minutes):
    program = refresh.build_selftest_plist(host_of("/r"), minutes)["ProgramArguments"]

    args = sched.parse_args(program[5:])

    assert (args.command, args.in_minutes, args.dry_run) == ("selftest", minutes, False)
    assert refresh.parse_args(["selftest"]).in_minutes == 2


def test_refresh_selftest_installs_the_job_and_deletes_its_file_at_once(tmp_path, capsys):
    world = World(tmp_path)

    code = world.refresh("selftest")

    assert code == 0
    assert rows(capsys) == [golden_row(world, "installed")]
    assert world.launchctl.verbs() == ["print", "print", "bootstrap"]
    assert world.plist_files() == []
    assert world.launchctl.states == {LABEL: "idle"}


def test_refresh_selftest_dry_run_changes_nothing(tmp_path, capsys):
    world = World(tmp_path)
    (world.repo / ".venv" / "bin" / "python").unlink()
    (world.repo / "scripts" / "schedule_feed_recorder.py").unlink()

    code = world.refresh("selftest", "--in-minutes", "5", "--dry-run")

    assert code == 0
    assert rows(capsys) == [golden_row(world, "would-install", 5)]
    assert world.launchctl.calls == []
    assert not world.agents.exists()
    assert not (world.repo / "data").exists()


@pytest.mark.parametrize("minutes", ["0", "61", "abc", "1.5", ""], ids=["0", "61", "abc", "1.5", "empty"])
def test_a_bad_refresh_selftest_minute_exits_2(tmp_path, capsys, minutes):
    world = World(tmp_path)

    with pytest.raises(SystemExit) as refused:
        refresh.main(["selftest", "--in-minutes", minutes], world.env())

    shown = capsys.readouterr().err
    assert refused.value.code == 2
    assert "argument --in-minutes: must be a whole number from 1 to 60" in shown
    assert world.launchctl.calls == []


@pytest.mark.parametrize("gone", ["python", "scheduler"])
def test_refresh_selftest_needs_the_project_python_and_the_scheduler(tmp_path, capsys, gone):
    world = World(tmp_path)
    path = {
        "python": world.repo / ".venv" / "bin" / "python",
        "scheduler": world.repo / "scripts" / "schedule_feed_recorder.py",
    }[gone]
    text = {"python": NO_PYTHON, "scheduler": NO_SCHEDULER}[gone].format(repo=world.repo)
    path.unlink()

    code = world.refresh("selftest")

    assert code == 2
    assert capsys.readouterr().err == f"schedule_feed_refresh: {text}\n"
    assert world.launchctl.calls == []


def test_refresh_selftest_with_a_failed_delete_exits_1_and_names_uninstall(tmp_path, capsys):
    world = World(tmp_path)
    fake = world.launchctl

    def read_only_after_the_load(args):
        done = fake(args)
        if args[0] == "bootstrap":
            world.agents.chmod(0o500)
        return done

    path = world.host().plist_path(LABEL)
    try:
        code = refresh.main(["selftest"], replace(world.env(), launchctl=read_only_after_the_load))
        error = unlink_error_text(path)
    finally:
        world.agents.chmod(0o700)

    assert code == 1
    assert capsys.readouterr().err == cannot_delete(error, path)
    assert [path.name for path in world.plist_files()] == [f"{LABEL}.plist"]


def test_a_keyboard_interrupt_in_the_refresh_selftest_install_leaves_no_file(tmp_path):
    world = World(tmp_path)
    world.launchctl.raises["bootstrap"] = KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        world.refresh("selftest")

    assert world.plist_files() == []


def test_refresh_selftest_runs_again_when_a_failed_delete_left_the_same_file(tmp_path, capsys):
    world = World(tmp_path)
    world.host().log_dir.mkdir(parents=True)
    world.agents.mkdir()
    (world.agents / f"{LABEL}.plist").write_bytes(plistlib.dumps(refresh.build_selftest_plist(world.host(), 2)))
    world.launchctl.states[LABEL] = "idle"

    code = world.refresh("selftest")

    verbs = world.launchctl.verbs()
    assert code == 0
    assert rows(capsys) == [golden_row(world, "installed")]
    assert verbs.index("bootout") < verbs.index("bootstrap")
    assert world.plist_files() == []


def _folder_in_place_of_the_file(world: World) -> None:
    world.agents.mkdir(parents=True, exist_ok=True)
    (world.agents / f"{LABEL}.plist").mkdir()


def _old_file_in_a_read_only_folder(world: World) -> None:
    world.agents.mkdir(parents=True, exist_ok=True)
    (world.agents / f"{LABEL}.plist").write_bytes(plistlib.dumps(refresh.build_selftest_plist(world.host(), 2)))
    world.agents.chmod(0o500)


FAILED_REMOVALS = {
    "folder-in-place-of-file": _folder_in_place_of_the_file,
    "read-only-agents-folder": _old_file_in_a_read_only_folder,
}


@pytest.mark.parametrize("prepare", FAILED_REMOVALS.values(), ids=FAILED_REMOVALS.keys())
def test_refresh_selftest_with_a_failed_removal_of_the_old_job_exits_1_and_names_uninstall(tmp_path, capsys, prepare):
    world = World(tmp_path)
    prepare(world)
    path = world.host().plist_path(LABEL)

    try:
        code = world.refresh("selftest")
        error = unlink_error_text(path)
    finally:
        world.agents.chmod(0o700)

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == cannot_remove(error, path)
    assert captured.out == ""
    assert "bootstrap" not in world.launchctl.verbs()


def test_the_refresh_selftest_row_shows_the_action_that_install_job_gave(tmp_path, capsys):
    world = World(tmp_path)
    fake = world.launchctl
    prints = []

    def running_at_the_second_print(args):
        if args[0] == "print":
            prints.append(args)
            if len(prints) == 2:
                return subprocess.CompletedProcess(list(args), 0, f"{args[1]} = {{\n\tstate = running\n}}\n", "")
        return fake(args)

    code = refresh.main(["selftest"], replace(world.env(), launchctl=running_at_the_second_print))

    assert code == 0
    assert rows(capsys) == [golden_row(world, "kept-running")]
    assert "bootstrap" not in fake.verbs()


def test_the_refresh_help_names_the_selftest_command(tmp_path, capsys):
    with pytest.raises(SystemExit):
        refresh.main(["--help"], World(tmp_path).env())

    # The usage line of a bad command could name `selftest` too, so the test reads the line of the command list.
    assert re.search(r"^\s+selftest\s+prove that", capsys.readouterr().out, re.MULTILINE)


def _fail_the_old_job_removal(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(env: sched.Env, label: str) -> str:
        raise OSError(errno.EIO, "boom")

    monkeypatch.setattr(sched, "uninstall_job", fail)


def _fail_the_delete_after_the_load(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    job_file = world.host().plist_path(LABEL)
    real_unlink = Path.unlink

    # `uninstall_job` also calls `unlink`, so the stand-in raises only after the fake launchctl saw `bootstrap`.
    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self == job_file and "bootstrap" in world.launchctl.verbs():
            raise OSError(errno.EIO, "boom")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)


NAMELESS_FAILURES = {
    "old-job": (_fail_the_old_job_removal, cannot_remove),
    "delete": (_fail_the_delete_after_the_load, cannot_delete),
}


@pytest.mark.parametrize(("fail", "line"), NAMELESS_FAILURES.values(), ids=NAMELESS_FAILURES.keys())
def test_the_selftest_lines_hold_the_file_path_when_the_error_has_no_file_name(
    tmp_path, capsys, monkeypatch, fail, line
):
    world = World(tmp_path)
    fail(world, monkeypatch)

    code = world.refresh("selftest")

    assert code == 1
    assert capsys.readouterr().err == line("[Errno 5] boom", world.host().plist_path(LABEL))


SELFTEST_DOC_LINES = (
    "On macOS 27.0.1, launchd removes a `LaunchOnlyOnce` job right after its one run and logs",
    '"service only configured to run once, removing". The file is gone by then, so no later login loads the job.',
    "Another launchd version can keep the job. Then `uninstall` removes it. The `uninstall_job` call comes first:",
    "a file that an earlier failed delete left would else keep an idle job with the same bytes.",
)

# The claim of iteration 30. The text is split, so that no file of the repo holds it whole (grep G18 of the SPEC).
OLD_CLAIM = "launchd keeps the loaded job until a " + "logout or"


def test_the_selftest_docstring_says_what_launchd_does():
    doc = " ".join((refresh.cmd_selftest.__doc__ or "").split())

    assert " ".join(SELFTEST_DOC_LINES) in doc
    assert OLD_CLAIM not in doc
