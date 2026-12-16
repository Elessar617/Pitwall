"""The `runnable` field of both status commands for a path that the user cannot reach or read, through main with a fake launchd."""

import contextlib
import errno
import json
import os
import plistlib
import stat
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, NamedTuple

import pytest
import schedule_feed_refresh as refresh
from schedule_feed_fakes import (  # noqa: F401 - pytest finds the fixture by name
    World,
    at,
    make_race,
    no_real_world,
)

pytestmark = pytest.mark.usefixtures("no_real_world")

RECORDER_LABEL = "dev.pitwall.feed-recorder.2026-23-race"
REFRESH_LABEL = "dev.pitwall.feed-refresh"
# One name of 300 characters is above the limit of 255 bytes for a name, so a stat of it fails with errno 63.
NAME_ABOVE_LIMIT = "a" * 300
# The item of ProgramArguments for each path: 2 is the Python, 4 is the program.
PATH_ITEMS = {"python": 2, "program": 4}


class Script(NamedTuple):
    """One status command: its world, its job label, how it runs `status`, its exit code for `runnable` false and its row keys."""

    build: Callable[[Path], World]
    label: str
    status: Callable[[World], int]
    exit_code: int
    keys: list[str]


def recorder_world(tmp_path: Path) -> World:
    world = World(tmp_path, [make_race(start=at(6, 13))])
    assert world.main("install") == 0
    return world


def refresh_world(tmp_path: Path) -> World:
    world = World(tmp_path)
    assert world.refresh("install") == 0
    return world


SCRIPTS = {
    "recorder": Script(
        recorder_world,
        RECORDER_LABEL,
        lambda world: world.main("status"),
        0,
        ["label", "loaded", "fires_local", "ends_utc", "out_dir", "runnable", "expired"],
    ),
    "refresh": Script(
        refresh_world,
        REFRESH_LABEL,
        lambda world: world.refresh("status"),
        1,
        ["label", "loaded", "runs_local", "runnable", "err_log"],
    ),
}
# One id for each script and each path.
SCRIPT_PATHS = [(script, path) for script in SCRIPTS for path in PATH_ITEMS]
SCRIPT_PATH_IDS = [f"{script}-{path}" for script, path in SCRIPT_PATHS]


def rewrite(
    world: World, label: str, change: Callable[[dict[str, Any]], None], fmt: plistlib.PlistFormat = plistlib.FMT_XML
) -> None:
    path = world.agents / f"{label}.plist"
    plist = plistlib.loads(path.read_bytes())
    change(plist)
    path.write_bytes(plistlib.dumps(plist, fmt=fmt))


@contextlib.contextmanager
def locked_folder(path: Path) -> Iterator[Path]:
    """A new empty folder with mode 0600, so a stat below it fails with errno 13.

    The folder keeps the owner read bit, because `rm_rf` of pytest must open a folder to delete it. A hard kill skips
    `finally`, and pytest then cannot delete a folder with mode 000 or 0200. The folder must stay empty: with no search bit
    pytest cannot remove an entry of it. The mode is 0700 again after the `with` block.
    """
    path.mkdir()
    path.chmod(0o600)
    try:
        yield path
    finally:
        path.chmod(0o700)


@contextlib.contextmanager
def mode_set(path: Path, mode: int) -> Iterator[Path]:
    """Give the path the mode, and give back its old mode in `finally`, so pytest can delete it."""
    old = stat.S_IMODE(path.stat().st_mode)
    path.chmod(mode)
    try:
        yield path
    finally:
        path.chmod(old)


def status_row(script: Script, world: World, capsys: pytest.CaptureFixture[str]) -> dict[str, object]:
    """Run `status`, check the exit code and that one row with the normal keys came out, and give the row."""
    capsys.readouterr()
    code = script.status(world)
    shown = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert code == script.exit_code
    assert len(shown) == 1
    assert list(shown[0]) == script.keys
    return shown[0]


def assert_loaded_and_not_runnable(row: dict[str, object]) -> None:
    assert row["loaded"] is True
    assert row["runnable"] is False


def test_a_locked_folder_keeps_the_read_bit_and_refuses_a_stat_below_it(tmp_path):
    with locked_folder(tmp_path / "locked") as locked:
        # The folder is empty and the user can open it, so `rm_rf` of pytest can delete it after a hard kill.
        assert os.listdir(locked) == []
        with pytest.raises(PermissionError) as refused:
            os.stat(locked / "file")
        assert refused.value.errno == errno.EACCES


@pytest.mark.parametrize(("name", "path"), SCRIPT_PATHS, ids=SCRIPT_PATH_IDS)
def test_status_marks_a_job_not_runnable_for_a_name_above_the_name_limit(tmp_path, capsys, name, path):
    script = SCRIPTS[name]
    world = script.build(tmp_path)
    bad = tmp_path / NAME_ABOVE_LIMIT
    with pytest.raises(OSError, match="File name too long"):
        bad.is_file()

    rewrite(world, script.label, lambda plist: plist["ProgramArguments"].__setitem__(PATH_ITEMS[path], str(bad)))

    assert_loaded_and_not_runnable(status_row(script, world, capsys))


@pytest.mark.parametrize(("name", "path"), SCRIPT_PATHS, ids=SCRIPT_PATH_IDS)
def test_status_marks_a_job_not_runnable_for_a_path_in_a_folder_with_no_search_bit(tmp_path, capsys, name, path):
    script = SCRIPTS[name]
    world = script.build(tmp_path)
    with locked_folder(tmp_path / "locked") as locked:
        bad = locked / "file"
        # The precondition: as the super user the stat succeeds, and the test fails here.
        with pytest.raises(PermissionError, match="Permission denied"):
            bad.is_file()

        rewrite(world, script.label, lambda plist: plist["ProgramArguments"].__setitem__(PATH_ITEMS[path], str(bad)))

        assert_loaded_and_not_runnable(status_row(script, world, capsys))


def test_refresh_status_marks_the_job_not_runnable_for_an_err_log_folder_that_the_user_cannot_reach(tmp_path, capsys):
    script = SCRIPTS["refresh"]
    world = script.build(tmp_path)
    with locked_folder(tmp_path / "locked") as locked:
        # The folder of the log lies below the locked folder, so the stat of the folder itself fails with errno 13.
        log = locked / "logs" / "err.log"
        with pytest.raises(PermissionError, match="Permission denied"):
            log.parent.is_dir()

        rewrite(world, REFRESH_LABEL, lambda plist: plist.__setitem__("StandardErrorPath", str(log)))
        row = status_row(script, world, capsys)

    assert_loaded_and_not_runnable(row)
    assert row["err_log"] == str(log)


def test_refresh_status_marks_the_job_not_runnable_for_an_err_log_folder_above_the_name_limit(tmp_path, capsys):
    script = SCRIPTS["refresh"]
    world = script.build(tmp_path)
    log = tmp_path / NAME_ABOVE_LIMIT / "err.log"
    with pytest.raises(OSError, match="File name too long"):
        log.parent.is_dir()

    rewrite(world, REFRESH_LABEL, lambda plist: plist.__setitem__("StandardErrorPath", str(log)))
    row = status_row(script, world, capsys)

    assert_loaded_and_not_runnable(row)
    assert row["err_log"] == str(log)


# The program of each script: the recorder runs `scripts/record_feed.py`, and the refresh job runs the scheduler.
PROGRAM_FILES = {"recorder": "record_feed.py", "refresh": "schedule_feed_recorder.py"}


@pytest.mark.parametrize("name", PROGRAM_FILES)
def test_status_marks_a_job_not_runnable_for_a_program_with_no_read_bit(tmp_path, capsys, name):
    script = SCRIPTS[name]
    world = script.build(tmp_path)
    program = world.repo / "scripts" / PROGRAM_FILES[name]
    program.chmod(0o000)
    # The precondition: as the super user the user can read the file, and the test fails here.
    assert not os.access(program, os.R_OK)

    assert_loaded_and_not_runnable(status_row(script, world, capsys))


# The mode of the Python, the mode of the program and the answer of `runnable` for each id. The purpose of each case:
# - python-only-execute-and-program-only-read: a swap of the two arguments of `can_run` gives false, not true.
# - python-only-read-and-program-read-and-execute: a swap gives true, not false.
# - python-read-and-execute-and-program-only-execute: the program has the execute bit and no read bit, so a program rule
#   "read bit or execute bit" gives true, not false. A swap also gives true.
ARGUMENT_ORDER_CASES = {
    "python-only-execute-and-program-only-read": (0o100, 0o400, True),
    "python-only-read-and-program-read-and-execute": (0o400, 0o500, False),
    "python-read-and-execute-and-program-only-execute": (0o500, 0o100, False),
}
ARGUMENT_ORDER_PAIRS = [(script, case) for script in SCRIPTS for case in ARGUMENT_ORDER_CASES]
ARGUMENT_ORDER_IDS = [f"{script}-{case}" for script, case in ARGUMENT_ORDER_PAIRS]


def job_path(world: World, label: str, path: str) -> Path:
    """The Python or the program of the job, as the job file names it."""
    plist = plistlib.loads((world.agents / f"{label}.plist").read_bytes())
    return Path(plist["ProgramArguments"][PATH_ITEMS[path]])


@pytest.mark.parametrize(("name", "case"), ARGUMENT_ORDER_PAIRS, ids=ARGUMENT_ORDER_IDS)
def test_status_checks_the_execute_bit_of_the_python_and_the_read_bit_of_the_program(tmp_path, capsys, name, case):
    script = SCRIPTS[name]
    world = script.build(tmp_path)
    python, program = job_path(world, script.label, "python"), job_path(world, script.label, "program")
    python_mode, program_mode, runnable = ARGUMENT_ORDER_CASES[case]
    # The test sets the modes of the two files, so each file must lie below tmp_path. A job file that names a real path
    # (for example the Python of the live job) would get a chmod, and a kill at that moment would leave the mode behind.
    for file in (python, program):
        assert tmp_path.resolve() in file.resolve().parents
    with mode_set(python, python_mode), mode_set(program, program_mode):
        # The preconditions: each file has the read bit and the execute bit of its mode. As the super user the test fails here.
        for file, mode in ((python, python_mode), (program, program_mode)):
            assert os.access(file, os.R_OK) == bool(mode & stat.S_IRUSR)
            assert os.access(file, os.X_OK) == bool(mode & stat.S_IXUSR)

        capsys.readouterr()
        code = script.status(world)
        shown = [json.loads(line) for line in capsys.readouterr().out.splitlines()]

    assert code == (0 if runnable else script.exit_code)
    assert [(row["loaded"], row["runnable"]) for row in shown] == [(True, runnable)]


def test_refresh_status_marks_the_job_not_runnable_for_an_err_log_folder_that_is_a_regular_file(tmp_path, capsys):
    script = SCRIPTS["refresh"]
    world = script.build(tmp_path)
    plain = tmp_path / "plain-file"
    plain.write_text("", encoding="utf-8")
    log = plain / "err.log"
    # The precondition: the path exists as a folder to `os.path.exists`, and its stat fails with errno 20.
    assert os.path.exists(log.parent)
    with pytest.raises(NotADirectoryError):
        os.stat(log)

    rewrite(world, REFRESH_LABEL, lambda plist: plist.__setitem__("StandardErrorPath", str(log)))
    row = status_row(script, world, capsys)

    assert_loaded_and_not_runnable(row)
    assert row["err_log"] == str(log)


@contextlib.contextmanager
def err_log_with_a_nul_byte(root: Path) -> Iterator[Path]:
    log = root / "err\0log"
    with pytest.raises(ValueError, match="embedded null character"):
        os.stat(log)
    yield log


@contextlib.contextmanager
def err_log_above_the_name_limit(root: Path) -> Iterator[Path]:
    log = root / NAME_ABOVE_LIMIT
    with pytest.raises(OSError, match="File name too long"):
        os.stat(log)
    yield log


@contextlib.contextmanager
def err_log_that_is_a_folder(root: Path) -> Iterator[Path]:
    log = root / "err.log"
    log.mkdir()
    yield log


@contextlib.contextmanager
def err_log_with_no_write_bit(root: Path) -> Iterator[Path]:
    log = root / "err.log"
    log.write_text("", encoding="utf-8")
    with mode_set(log, 0o444):
        # The precondition: as the super user the user can write the file, and the test fails here.
        assert not os.access(log, os.W_OK)
        yield log


@contextlib.contextmanager
def err_log_that_is_a_link_to_a_file_that_the_user_can_write(root: Path) -> Iterator[Path]:
    target = root / "target.log"
    target.write_text("", encoding="utf-8")
    log = root / "err.log"
    log.symlink_to(target)
    # The preconditions: `lstat` of the link shows a link, and `stat` follows it to a regular file.
    assert not stat.S_ISREG(os.lstat(log).st_mode)
    assert stat.S_ISREG(os.stat(log).st_mode)
    yield log


@contextlib.contextmanager
def err_log_that_only_the_user_can_write(root: Path) -> Iterator[Path]:
    log = root / "err.log"
    log.write_text("", encoding="utf-8")
    with mode_set(log, 0o200):
        # The preconditions: the user can write the file but not read it. As the super user the test fails here.
        assert os.access(log, os.W_OK)
        assert not os.access(log, os.R_OK)
        yield log


@contextlib.contextmanager
def err_log_that_is_a_link_with_no_target_in_a_missing_folder(root: Path) -> Iterator[Path]:
    log = root / "err.log"
    log.symlink_to(root / "missing" / "target.log")
    # The preconditions: the link exists, its stat gives errno 2, and the folder of the target is missing.
    assert os.path.lexists(log)
    with pytest.raises(FileNotFoundError):
        os.stat(log)
    assert not (root / "missing").exists()
    yield log


@contextlib.contextmanager
def err_log_that_is_a_link_with_no_target_in_a_folder_that_the_user_can_write(root: Path) -> Iterator[Path]:
    log = root / "err.log"
    log.symlink_to(root / "target.log")
    # The preconditions: the link exists, its stat gives errno 2, and the folder of the target is writable.
    assert os.path.lexists(log)
    with pytest.raises(FileNotFoundError):
        os.stat(log)
    assert os.access(root, os.W_OK)
    yield log


@contextlib.contextmanager
def err_log_that_is_a_link_with_a_target_that_ends_with_a_slash(root: Path) -> Iterator[Path]:
    log = root / "err.log"
    log.symlink_to(f"{root}/target.log/")
    # The preconditions: the link exists, its stat gives errno 2, and `os.path.realpath` drops the slash of the target.
    assert os.path.lexists(log)
    with pytest.raises(FileNotFoundError):
        os.stat(log)
    assert os.path.realpath(log) == f"{root}/target.log"
    yield log


@contextlib.contextmanager
def no_err_log_in_a_folder_with_no_write_bit(root: Path) -> Iterator[Path]:
    folder = root / "logs"
    folder.mkdir()
    with mode_set(folder, 0o500):
        # The precondition: as the super user the user can write the folder, and the test fails here.
        assert not os.access(folder, os.W_OK | os.X_OK)
        yield folder / "err.log"


@contextlib.contextmanager
def no_err_log_in_a_folder_with_no_search_bit(root: Path) -> Iterator[Path]:
    folder = root / "logs"
    folder.mkdir()
    with mode_set(folder, 0o600):
        # The precondition: the user can read and write the folder but not search it. The read bit keeps the folder
        # deletable after a hard kill. As the super user the test fails here.
        assert os.access(folder, os.R_OK)
        assert os.access(folder, os.W_OK)
        assert not os.access(folder, os.X_OK)
        yield folder / "err.log"


@contextlib.contextmanager
def no_err_log_in_a_missing_folder(root: Path) -> Iterator[Path]:
    log = root / "missing" / "err.log"
    assert not log.parent.exists()
    yield log


@contextlib.contextmanager
def err_log_that_the_user_can_write(root: Path) -> Iterator[Path]:
    log = root / "err.log"
    log.write_text("", encoding="utf-8")
    yield log


@contextlib.contextmanager
def no_err_log_in_a_folder_that_the_user_can_write(root: Path) -> Iterator[Path]:
    folder = root / "logs"
    folder.mkdir()
    yield folder / "err.log"


@contextlib.contextmanager
def err_log_that_is_a_fifo(root: Path) -> Iterator[Path]:
    """A FIFO. The stat of it opens nothing, so no read of the test waits for a writer."""
    log = root / "err.log"
    os.mkfifo(log)
    # The preconditions: the write bit alone does not refuse a FIFO, and its kind is not a regular file.
    assert os.access(log, os.W_OK)
    assert stat.S_ISFIFO(os.stat(log).st_mode)
    yield log


# One id for each err log that launchd cannot open (the cases of rule R4 of the SPEC). The path of the log lies in `root`.
BAD_ERR_LOGS = {
    "nul-byte": err_log_with_a_nul_byte,
    "name-above-the-limit": err_log_above_the_name_limit,
    "folder": err_log_that_is_a_folder,
    "fifo": err_log_that_is_a_fifo,
    "link-with-no-target-in-a-missing-folder": err_log_that_is_a_link_with_no_target_in_a_missing_folder,
    "link-with-no-target-in-a-folder-that-the-user-can-write": err_log_that_is_a_link_with_no_target_in_a_folder_that_the_user_can_write,
    "link-with-a-target-that-ends-with-a-slash": err_log_that_is_a_link_with_a_target_that_ends_with_a_slash,
    "no-write-bit": err_log_with_no_write_bit,
    "folder-with-no-write-bit": no_err_log_in_a_folder_with_no_write_bit,
    "folder-with-no-search-bit": no_err_log_in_a_folder_with_no_search_bit,
    "missing-folder": no_err_log_in_a_missing_folder,
}
GOOD_ERR_LOGS = {
    "file-that-the-user-can-write": err_log_that_the_user_can_write,
    "link-to-a-file-that-the-user-can-write": err_log_that_is_a_link_to_a_file_that_the_user_can_write,
    "file-with-only-the-write-bit": err_log_that_only_the_user_can_write,
    "no-file-in-a-folder-that-the-user-can-write": no_err_log_in_a_folder_that_the_user_can_write,
}


@pytest.mark.parametrize("case", BAD_ERR_LOGS.values(), ids=BAD_ERR_LOGS.keys())
def test_refresh_status_marks_the_job_not_runnable_for_an_err_log_that_launchd_cannot_open(tmp_path, capsys, case):
    script = SCRIPTS["refresh"]
    world = script.build(tmp_path)
    root = tmp_path / "root"
    root.mkdir()
    with case(root) as log:
        rewrite(
            world, REFRESH_LABEL, lambda plist: plist.__setitem__("StandardErrorPath", str(log)), plistlib.FMT_BINARY
        )
        row = status_row(script, world, capsys)

    assert_loaded_and_not_runnable(row)
    assert row["err_log"] == str(log)


@pytest.mark.parametrize("case", GOOD_ERR_LOGS.values(), ids=GOOD_ERR_LOGS.keys())
def test_refresh_status_marks_the_job_runnable_for_an_err_log_that_launchd_can_open(tmp_path, capsys, case):
    script = SCRIPTS["refresh"]
    world = script.build(tmp_path)
    root = tmp_path / "root"
    root.mkdir()
    with case(root) as log:
        rewrite(
            world, REFRESH_LABEL, lambda plist: plist.__setitem__("StandardErrorPath", str(log)), plistlib.FMT_BINARY
        )
        capsys.readouterr()
        code = script.status(world)
        shown = [json.loads(line) for line in capsys.readouterr().out.splitlines()]

    assert code == 0
    assert [row["runnable"] for row in shown] == [True]
    assert shown[0]["err_log"] == str(log)


# The rule of the err log, copied from the SPEC. The two refresh texts that state `runnable` hold this one sentence.
ERR_LOG_RULE = "The err log of the job must be absolute, and it is a regular file that the user can write, or no file has its name and its folder is a folder that the user can write and search."
ERR_LOG_RULE_TEXTS = {
    "refresh-is-runnable": refresh._is_runnable.__doc__,
    "refresh-cmd-status": refresh.cmd_status.__doc__,
}


@pytest.mark.parametrize("text", ERR_LOG_RULE_TEXTS.values(), ids=ERR_LOG_RULE_TEXTS.keys())
def test_each_refresh_text_of_the_err_log_rule_states_it_in_the_same_words(text):
    assert ERR_LOG_RULE in " ".join((text or "").split())


# The ending of a path text, for each id. A `Path` drops both endings, so the test writes the text into the job file.
RAW_ENDINGS = {"slash": "/", "slash-dot": "/."}
ENDING_CASES = [(script, path, ending) for script, path in SCRIPT_PATHS for ending in RAW_ENDINGS]
ENDING_CASE_IDS = [f"{script}-{path}-{ending}" for script, path, ending in ENDING_CASES]


@pytest.mark.parametrize(("name", "path", "ending"), ENDING_CASES, ids=ENDING_CASE_IDS)
def test_status_marks_a_job_not_runnable_for_a_path_that_ends_with_a_slash_or_a_slash_dot(
    tmp_path, capsys, name, path, ending
):
    script = SCRIPTS[name]
    world = script.build(tmp_path)
    item = PATH_ITEMS[path]

    def add_the_ending(plist: dict[str, Any]) -> None:
        # The precondition: the path without the ending is a file, and the `Path` of the text drops the ending.
        assert os.path.isfile(plist["ProgramArguments"][item])
        plist["ProgramArguments"][item] += RAW_ENDINGS[ending]
        assert str(Path(plist["ProgramArguments"][item])) == plist["ProgramArguments"][item].removesuffix(
            RAW_ENDINGS[ending]
        )

    rewrite(world, script.label, add_the_ending)

    assert_loaded_and_not_runnable(status_row(script, world, capsys))


# One err log text for each id: a file that the user can write, and a new file in a folder that the user can write.
RAW_ERR_LOGS = {"file": err_log_that_the_user_can_write, "new-file": no_err_log_in_a_folder_that_the_user_can_write}
RAW_ERR_LOG_CASES = [(case, ending) for case in RAW_ERR_LOGS for ending in RAW_ENDINGS]
RAW_ERR_LOG_IDS = [f"{case}-{ending}" for case, ending in RAW_ERR_LOG_CASES]


@pytest.mark.parametrize(("case", "ending"), RAW_ERR_LOG_CASES, ids=RAW_ERR_LOG_IDS)
def test_refresh_status_marks_the_job_not_runnable_for_an_err_log_that_ends_with_a_slash_or_a_slash_dot(
    tmp_path, capsys, case, ending
):
    script = SCRIPTS["refresh"]
    world = script.build(tmp_path)
    root = tmp_path / "root"
    root.mkdir()
    with RAW_ERR_LOGS[case](root) as log:
        text = str(log) + RAW_ENDINGS[ending]
        rewrite(world, REFRESH_LABEL, lambda plist: plist.__setitem__("StandardErrorPath", str(log)))
        # The precondition: the same log with no ending is runnable, and a `Path` drops the ending.
        capsys.readouterr()
        code = script.status(world)
        assert code == 0
        assert [json.loads(line)["runnable"] for line in capsys.readouterr().out.splitlines()] == [True]
        assert str(Path(text)) == str(log)
        rewrite(world, REFRESH_LABEL, lambda plist: plist.__setitem__("StandardErrorPath", text))
        row = status_row(script, world, capsys)

    assert_loaded_and_not_runnable(row)
    assert row["err_log"] == text


def test_refresh_status_marks_the_job_not_runnable_for_a_relative_err_log_of_a_file_that_exists(tmp_path, capsys):
    script = SCRIPTS["refresh"]
    world = script.build(tmp_path)
    root = tmp_path / "root"
    root.mkdir()
    (root / "err.log").write_text("", encoding="utf-8")
    with contextlib.chdir(root):
        # The precondition: the file exists below the folder of the run, so only the rule of the absolute path refuses it.
        assert os.access("err.log", os.W_OK)

        rewrite(world, REFRESH_LABEL, lambda plist: plist.__setitem__("StandardErrorPath", "err.log"))
        row = status_row(script, world, capsys)

    assert_loaded_and_not_runnable(row)
    assert row["err_log"] == "err.log"


# The err logs that the owner repairs by removing them (line C7 of the checklist): a folder, a FIFO and a link with no target.
REMOVABLE_ERR_LOGS = {
    name: BAD_ERR_LOGS[name]
    for name in (
        "folder",
        "fifo",
        "link-with-no-target-in-a-missing-folder",
        "link-with-a-target-that-ends-with-a-slash",
    )
}


@pytest.mark.parametrize("case", REMOVABLE_ERR_LOGS.values(), ids=REMOVABLE_ERR_LOGS.keys())
def test_refresh_status_marks_the_job_runnable_again_when_the_owner_removes_the_err_log(tmp_path, capsys, case):
    script = SCRIPTS["refresh"]
    world = script.build(tmp_path)
    root = tmp_path / "root"
    root.mkdir()
    with case(root) as log:
        rewrite(world, REFRESH_LABEL, lambda plist: plist.__setitem__("StandardErrorPath", str(log)))
        assert_loaded_and_not_runnable(status_row(script, world, capsys))

        if log.is_dir() and not log.is_symlink():
            log.rmdir()
        else:
            log.unlink()
        capsys.readouterr()
        code = script.status(world)
        shown = [json.loads(line) for line in capsys.readouterr().out.splitlines()]

    assert code == 0
    assert [row["runnable"] for row in shown] == [True]


def test_install_again_keeps_an_err_log_that_is_a_folder_so_the_job_stays_not_runnable(tmp_path, capsys):
    script = SCRIPTS["refresh"]
    world = script.build(tmp_path)
    log = world.host().log_dir / f"{REFRESH_LABEL}.err.log"
    log.mkdir()
    assert_loaded_and_not_runnable(status_row(script, world, capsys))

    assert world.refresh("install") == 0

    assert log.is_dir()
    assert_loaded_and_not_runnable(status_row(script, world, capsys))


# One edit of the job file for each id: the item of ProgramArguments, or the err log (None), and the ending that it gets.
HAND_EDITS = {
    "python-slash": ("python", "/"),
    "program-slash-dot": ("program", "/."),
    "err-log-slash": (None, "/"),
    "err-log-slash-dot": (None, "/."),
}


@pytest.mark.parametrize(("item", "ending"), HAND_EDITS.values(), ids=HAND_EDITS.keys())
def test_install_again_writes_the_job_file_again_after_a_hand_edit_of_a_path(tmp_path, capsys, item, ending):
    script = SCRIPTS["refresh"]
    world = script.build(tmp_path)

    def edit(plist: dict[str, Any]) -> None:
        if item is None:
            plist["StandardErrorPath"] += ending
        else:
            plist["ProgramArguments"][PATH_ITEMS[item]] += ending

    rewrite(world, REFRESH_LABEL, edit, plistlib.FMT_BINARY)
    assert_loaded_and_not_runnable(status_row(script, world, capsys))

    assert world.refresh("install") == 0
    capsys.readouterr()
    code = script.status(world)
    shown = [json.loads(line) for line in capsys.readouterr().out.splitlines()]

    assert code == 0
    assert [row["runnable"] for row in shown] == [True]
