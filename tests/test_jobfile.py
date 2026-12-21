"""The job file module: the names that the scheduler and the refresh script share, and its import rule."""

import ast
import contextlib
import errno
import os
import re
import stat
import sys
import tempfile
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import schedule_feed_recorder as sched
import schedule_feed_refresh as refresh

import pitwall.jobfile as jobfile

JOBFILE = Path(__file__).resolve().parents[1] / "src" / "pitwall" / "jobfile.py"


def test_the_scheduler_and_the_refresh_script_use_the_names_of_pitwall_jobfile():
    assert sched.PLIST_MODE is jobfile.PLIST_MODE
    assert sched.replace_file is jobfile.replace_file
    assert sched.time_fields_fit is jobfile.time_fields_fit
    assert refresh.TIME_FIELD_RANGES is jobfile.TIME_FIELD_RANGES


def _imported_modules(path: Path) -> set[str]:
    """The full dotted name of each module that the file imports."""
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        if isinstance(node, ast.ImportFrom) and node.module is not None:
            modules.add(node.module)
    return modules


def test_the_job_file_module_imports_only_the_standard_library_and_pitwall_jobio():
    modules = _imported_modules(JOBFILE)

    # A job program runs under -I, so each module that it loads must import no more than this.
    assert modules
    assert all(name.split(".")[0] in sys.stdlib_module_names or name == "pitwall.jobio" for name in modules)


def when_the_scratch_file_is(moment: str, act: Callable[[Path], None], monkeypatch: pytest.MonkeyPatch) -> None:
    """Call `act` with the path of the scratch file, directly after replace_file makes it or directly after the close."""
    make, open_descriptor = tempfile.mkstemp, os.fdopen
    scratch_files: list[Path] = []

    def make_then_act(**options: Any) -> tuple[int, str]:
        descriptor, name = make(**options)
        scratch_files.append(Path(name))
        if moment == "made":
            act(scratch_files[0])
        return descriptor, name

    @contextlib.contextmanager
    def close_then_act(descriptor: int, mode: str) -> Iterator[Any]:
        with open_descriptor(descriptor, mode) as handle:
            yield handle
        if moment == "closed":
            act(scratch_files[0])

    monkeypatch.setattr(jobfile.tempfile, "mkstemp", make_then_act)
    monkeypatch.setattr(jobfile.os, "fdopen", close_then_act)


def test_replace_file_makes_its_scratch_file_next_to_the_target_and_not_as_a_plist(tmp_path, monkeypatch):
    scratch_files: list[Path] = []
    when_the_scratch_file_is("made", scratch_files.append, monkeypatch)

    jobfile.replace_file(tmp_path / "job.plist", b"new", "job")

    # The same folder, because a rename to another disk fails. Another suffix, because launchd loads each *.plist.
    assert [(path.parent, path.suffix) for path in scratch_files] == [(tmp_path, ".scratch")]
    assert (tmp_path / "job.plist").read_bytes() == b"new"


@pytest.mark.parametrize("make_link", [Path.symlink_to, Path.hardlink_to], ids=["symlink", "hard-link"])
@pytest.mark.parametrize("moment", ["made", "closed"])
def test_replace_file_keeps_the_mode_of_a_file_when_a_link_to_it_takes_the_scratch_name(
    tmp_path, monkeypatch, moment, make_link
):
    private = tmp_path / "private"
    private.write_text("keep me\n")
    private.chmod(0o600)
    links: list[Path] = []

    def put_a_link(scratch: Path) -> None:
        scratch.unlink()
        make_link(scratch, private)
        links.append(scratch)

    when_the_scratch_file_is(moment, put_a_link, monkeypatch)

    jobfile.replace_file(tmp_path / "out", b"new", "job")

    assert len(links) == 1
    assert stat.S_IMODE(private.stat().st_mode) == 0o600
    assert private.read_text() == "keep me\n"


def test_read_job_bytes_gives_the_bytes_of_a_file_at_the_limit(tmp_path):
    path = tmp_path / "job.plist"
    path.write_bytes(b"x" * 10)

    assert jobfile.read_job_bytes(path, 10) == b"x" * 10


def test_read_job_bytes_gives_none_for_a_file_one_byte_over_the_limit(tmp_path):
    path = tmp_path / "job.plist"
    path.write_bytes(b"x" * 11)

    assert jobfile.read_job_bytes(path, 10) is None


def test_read_job_bytes_raises_file_not_found_for_a_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        jobfile.read_job_bytes(tmp_path / "gone.plist", 10)


# One state of a FIFO for each id: no writer, a writer that sent nothing, a writer that sent 8 bytes.
FIFO_STATES = {"no-writer": None, "idle-writer": b"", "writer-sent-8-bytes": b"<plist/>"}


@contextlib.contextmanager
def held_fifo(path: Path, sent: bytes | None) -> Iterator[int | None]:
    """A FIFO at the path. With `sent` None no process holds it. Else one non-blocking descriptor holds it and sent the bytes.

    The descriptor never waits, so a read by mistake fails at once and cannot hang a test. It closes in `finally`.
    """
    os.mkfifo(path)
    held = None if sent is None else os.open(path, os.O_RDWR | os.O_NONBLOCK)
    try:
        if held is not None and sent:
            os.write(held, sent)
        yield held
    finally:
        if held is not None:
            os.close(held)


@pytest.mark.parametrize("sent", FIFO_STATES.values(), ids=FIFO_STATES.keys())
def test_read_job_bytes_names_a_fifo_in_its_error(tmp_path, sent):
    path = tmp_path / "job.plist"

    with held_fifo(path, sent), pytest.raises(OSError, match=re.escape(f"{path}: not a regular file")):
        jobfile.read_job_bytes(path, 65536)


def test_read_job_bytes_reads_no_byte_of_a_fifo(tmp_path):
    path = tmp_path / "job.plist"

    with held_fifo(path, b"<plist/>") as held:
        assert held is not None
        with pytest.raises(OSError, match="not a regular file"):
            jobfile.read_job_bytes(path, 65536)

        # The descriptor does not wait. A read that took the bytes leaves the pipe empty, and this read fails at once.
        assert os.read(held, 64) == b"<plist/>"


@pytest.fixture
def run_tree(tmp_path, monkeypatch):
    """A folder with an executable Python and a program file. The test runs in that folder, so a relative name exists."""
    python = tmp_path / "python"
    python.write_text("", encoding="utf-8")
    python.chmod(0o755)
    (tmp_path / "program.py").write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def link_python(root: Path) -> tuple[Path, Path]:
    (root / "python-link").symlink_to(root / "python")
    return root / "python-link", root / "program.py"


def folder_python(root: Path) -> tuple[Path, Path]:
    (root / "python-dir").mkdir()
    return root / "python-dir", root / "program.py"


def no_execute_bit(root: Path) -> tuple[Path, Path]:
    (root / "python").chmod(0o644)
    return root / "python", root / "program.py"


def folder_program(root: Path) -> tuple[Path, Path]:
    (root / "program-dir").mkdir()
    return root / "python", root / "program-dir"


# One pair of paths for each id, and the answer of can_run. A relative name exists in the folder of the test, so only
# the rule of the absolute path can refuse it.
CAN_RUN_CASES = {
    "executable-python-and-program-file": (lambda root: (root / "python", root / "program.py"), True),
    "python-is-a-link-to-an-executable-file": (link_python, True),
    "python-is-a-folder": (folder_python, False),
    "python-has-no-execute-bit": (no_execute_bit, False),
    "program-is-a-folder": (folder_program, False),
}


@pytest.mark.parametrize(("build", "expected"), CAN_RUN_CASES.values(), ids=CAN_RUN_CASES.keys())
def test_can_run_gives_the_answer_of_the_disk_for_each_kind_of_path(run_tree, build, expected):
    python, program = build(run_tree)

    assert jobfile.can_run(python, program) is expected


def test_can_run_refuses_a_relative_python_and_a_relative_program(run_tree):
    assert jobfile.can_run(run_tree / "python", run_tree / "program.py") is True
    assert jobfile.can_run(Path("python"), run_tree / "program.py") is False
    assert jobfile.can_run(run_tree / "python", Path("program.py")) is False


def test_can_run_refuses_a_missing_python_and_a_missing_program(run_tree):
    assert jobfile.can_run(run_tree / "gone", run_tree / "program.py") is False
    assert jobfile.can_run(run_tree / "python", run_tree / "gone.py") is False


def test_floor_minute_sets_the_seconds_and_microseconds_to_zero():
    moment = datetime(2026, 12, 15, 14, 30, 45, 123456, tzinfo=UTC)

    assert jobfile.floor_minute(moment) == datetime(2026, 12, 15, 14, 30, tzinfo=UTC)


# One moment for each id and the first whole minute at or after it.
CEIL_CASES = {
    "whole-minute": (datetime(2026, 12, 15, 14, 30, tzinfo=UTC), datetime(2026, 12, 15, 14, 30, tzinfo=UTC)),
    "one-microsecond-over": (
        datetime(2026, 12, 15, 14, 30, 0, 1, tzinfo=UTC),
        datetime(2026, 12, 15, 14, 31, tzinfo=UTC),
    ),
    "next-hour": (datetime(2026, 12, 15, 14, 59, 30, tzinfo=UTC), datetime(2026, 12, 15, 15, 0, tzinfo=UTC)),
}


@pytest.mark.parametrize(("moment", "expected"), CEIL_CASES.values(), ids=CEIL_CASES.keys())
def test_ceil_minute_gives_the_first_whole_minute_at_or_after_the_moment(moment, expected):
    assert jobfile.ceil_minute(moment) == expected


def test_can_run_gives_false_for_a_nul_byte_in_the_python_path(run_tree):
    # `os.access` raises ValueError for a NUL byte, so the check of the file must come first.
    assert jobfile.can_run(Path(f"{run_tree}/python\0x"), run_tree / "program.py") is False


def test_can_run_gives_false_for_a_nul_byte_in_the_program_path(run_tree):
    assert jobfile.can_run(run_tree / "python", Path(f"{run_tree}/program.py\0x")) is False


def test_read_job_bytes_names_a_device_in_its_error(tmp_path):
    link = tmp_path / "job.plist"
    link.symlink_to("/dev/null")

    with pytest.raises(OSError, match=re.escape(f"{link}: not a regular file")):
        jobfile.read_job_bytes(link, 65536)


# One name of 300 characters is above the limit of 255 bytes for a name, so a stat of it fails with errno 63.
NAME_ABOVE_LIMIT = "a" * 300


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


def test_a_locked_folder_keeps_the_read_bit_and_refuses_a_stat_below_it(tmp_path):
    with locked_folder(tmp_path / "locked") as locked:
        # The folder is empty and the user can open it, so `rm_rf` of pytest can delete it after a hard kill.
        assert os.listdir(locked) == []
        with pytest.raises(PermissionError) as refused:
            os.stat(locked / "file")
        assert refused.value.errno == errno.EACCES


def pair_with_bad_path(root: Path, side: str, bad: Path) -> tuple[Path, Path]:
    """The valid pair of `run_tree`, with the Python or the program replaced by the bad path."""
    return (bad, root / "program.py") if side == "python" else (root / "python", bad)


@pytest.mark.parametrize("side", ["python", "program"])
def test_can_run_gives_false_for_a_name_above_the_name_limit(run_tree, side):
    bad = run_tree / NAME_ABOVE_LIMIT
    # The precondition: the stat raises, so the test fails loud where the rule would raise.
    # `os.stat` and not `Path.is_file`: from Python 3.14 on, `Path.is_file` gives False for this path.
    with pytest.raises(OSError, match="File name too long"):
        os.stat(bad)

    assert jobfile.can_run(*pair_with_bad_path(run_tree, side, bad)) is False


@pytest.mark.parametrize("side", ["python", "program"])
def test_can_run_gives_false_for_a_path_in_a_folder_with_no_search_bit(run_tree, side):
    with locked_folder(run_tree / "locked") as locked:
        bad = locked / "file"
        # The precondition: as the super user the stat succeeds, and the test fails here.
        with pytest.raises(PermissionError, match="Permission denied"):
            os.stat(bad)

        assert jobfile.can_run(*pair_with_bad_path(run_tree, side, bad)) is False


def test_can_run_gives_false_for_a_program_with_no_read_bit(run_tree):
    program = run_tree / "program.py"
    program.chmod(0o000)
    # The precondition: as the super user the user can read the file, and the test fails here.
    assert not os.access(program, os.R_OK)

    assert jobfile.can_run(run_tree / "python", program) is False


def test_can_run_gives_true_for_a_program_with_only_the_read_bit(run_tree):
    program = run_tree / "program.py"
    program.chmod(0o444)
    # The precondition: as the super user the user can write the file, and the test fails here.
    assert not os.access(program, os.W_OK)

    assert jobfile.can_run(run_tree / "python", program) is True


def test_can_run_gives_false_for_a_program_with_only_the_write_bit(run_tree):
    program = run_tree / "program.py"
    program.chmod(0o200)
    # The precondition: as the super user the user can read the file, and the test fails here.
    assert not os.access(program, os.R_OK)

    assert jobfile.can_run(run_tree / "python", program) is False


# The rule of `runnable`, copied from the SPEC. Each text that states it holds this one sentence.
RUNNABLE_RULE = "`runnable` is false for a path that is not absolute, for a Python or a program that is not a regular file, for a Python with no execute bit, for a program with no read bit, and for a path that the user cannot reach."
RULE_TEXTS = {
    "can_run": jobfile.can_run.__doc__,
    "recorder-read-job-file": sched._read_job_file.__doc__,
    "refresh-is-runnable": refresh._is_runnable.__doc__,
    "refresh-cmd-status": refresh.cmd_status.__doc__,
}


@pytest.mark.parametrize("text", RULE_TEXTS.values(), ids=RULE_TEXTS.keys())
def test_each_text_of_the_runnable_rule_states_it_in_the_same_words(text):
    # The test joins the white space, so a line break inside the sentence does not matter.
    assert RUNNABLE_RULE in " ".join((text or "").split())


# The ending of a path text, for each id. A `Path` drops both endings, so a test gives `can_run` the text.
RAW_ENDINGS = {"slash": "/", "slash-dot": "/."}


@pytest.mark.parametrize("side", ["python", "program"])
@pytest.mark.parametrize("ending", RAW_ENDINGS.values(), ids=RAW_ENDINGS.keys())
def test_can_run_gives_false_for_the_text_of_a_file_that_ends_with_a_slash_or_a_slash_dot(run_tree, side, ending):
    python, program = str(run_tree / "python"), str(run_tree / "program.py")
    # The precondition: the same texts with no ending give True, so the ending is the only cause.
    assert jobfile.can_run(python, program) is True
    assert str(Path(python + ending)) == python

    pair = (python + ending, program) if side == "python" else (python, program + ending)

    assert jobfile.can_run(*pair) is False


def test_can_run_takes_the_text_of_a_path_and_a_path_alike():
    program = sys.executable
    assert jobfile.can_run(program, Path(program)) is True
    assert jobfile.can_run(Path(program), program) is True
    assert jobfile.can_run(program.removeprefix("/"), program) is False
    assert jobfile.can_run(program, "") is False


# The sentences about the raw ending of a path, copied from the SPEC. Each text that states `runnable` holds one of them,
# and each names the paths that its rule checks: the two programs for `can_run` and the recorder, and the err log too for the refresh script.
PROGRAM_ENDING_RULE = "`runnable` is false for a Python path or a program path that ends with `/` or `/.`."
ERR_LOG_ENDING_RULE = (
    "`runnable` is false for a Python path, a program path or an err log path that ends with `/` or `/.`."
)
ENDING_RULES = {
    "can_run": PROGRAM_ENDING_RULE,
    "recorder-read-job-file": PROGRAM_ENDING_RULE,
    "refresh-is-runnable": ERR_LOG_ENDING_RULE,
    "refresh-cmd-status": ERR_LOG_ENDING_RULE,
}


@pytest.mark.parametrize("name", ENDING_RULES)
def test_each_text_of_the_runnable_rule_states_the_raw_ending_in_the_same_words(name):
    assert ENDING_RULES[name] in " ".join((RULE_TEXTS[name] or "").split())
