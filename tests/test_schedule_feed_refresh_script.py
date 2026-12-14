"""The refresh script as a program. It imports its sibling scheduler, so it runs with no `-I`, and it keeps its exit codes."""

import subprocess
import sys
from pathlib import Path

import schedule_feed_refresh as refresh

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "schedule_feed_refresh.py"


def test_the_refresh_script_prints_help_and_exits_0(tmp_path):
    # HOME is an empty temp folder, so nothing in the child reaches the real launch agents. Both runs end inside argparse.
    command = [sys.executable, str(SCRIPT), "--help"]
    done = subprocess.run(command, capture_output=True, text=True, check=False, timeout=30, env={"HOME": str(tmp_path)})  # noqa: S603 - the command is a fixed list built in this test

    assert done.returncode == 0
    assert all(name in done.stdout for name in ("install", "uninstall"))
    assert refresh.EXIT_CODES_TEXT in done.stdout
    assert done.stderr == ""


def test_the_refresh_script_exits_2_for_a_bad_command_with_no_traceback(tmp_path):
    command = [sys.executable, str(SCRIPT), "frobnicate"]
    done = subprocess.run(command, capture_output=True, text=True, check=False, timeout=30, env={"HOME": str(tmp_path)})  # noqa: S603 - the command is a fixed list built in this test

    assert done.returncode == 2
    assert "usage:" in done.stderr
    assert "Traceback" not in done.stderr
    assert done.stdout == ""
