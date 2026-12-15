"""The job file module: the names that the scheduler and the refresh script share, and its import rule."""

import ast
import sys
from pathlib import Path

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
