"""The feed recorder scheduler as a program: it runs under `python -I` and keeps its exit code contract."""

import subprocess
import sys
from pathlib import Path

import schedule_feed_recorder as sched

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "schedule_feed_recorder.py"


def test_the_script_prints_help_and_exits_0(tmp_path):
    # HOME is an empty temp folder, so nothing in the child reaches the real launch agents.
    command = [sys.executable, "-I", str(SCRIPT), "--help"]
    done = subprocess.run(command, capture_output=True, text=True, check=False, env={"HOME": str(tmp_path)})  # noqa: S603 - the command is a fixed list built in this test

    assert done.returncode == 0
    assert all(name in done.stdout for name in ("install", "selftest", "status", "uninstall"))
    assert sched.EXIT_CODES_TEXT in done.stdout
    assert done.stderr == ""


def test_the_script_exits_2_for_a_bad_command_with_no_traceback(tmp_path):
    command = [sys.executable, "-I", str(SCRIPT), "frobnicate"]
    done = subprocess.run(command, capture_output=True, text=True, check=False, env={"HOME": str(tmp_path)})  # noqa: S603 - the command is a fixed list built in this test

    assert done.returncode == 2
    assert "usage:" in done.stderr
    assert "Traceback" not in done.stderr
    assert done.stdout == ""
