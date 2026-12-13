"""The feed recorder scheduler as a program: it runs under `python -I` and keeps its exit code contract."""

import os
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


# The child puts the scripts folder and the tests folder on its path, because it runs with no pytest configuration.
CLOSED_PIPE_CHILD = """
import sys
from pathlib import Path

sys.path[:0] = [sys.argv[1], sys.argv[2]]
from schedule_feed_fakes import World
from schedule_feed_recorder import main

sys.exit(main(["selftest", "--dry-run"], World(Path(sys.argv[3])).env()))
"""


def test_a_closed_pipe_gives_exit_74_and_one_stderr_line(tmp_path):
    read_end, write_end = os.pipe()
    os.close(read_end)
    command = [sys.executable, "-c", CLOSED_PIPE_CHILD, str(SCRIPT.parent), str(Path(__file__).parent), str(tmp_path)]
    try:
        done = subprocess.run(  # noqa: S603 - the command is a fixed list built in this test
            command, stdout=write_end, stderr=subprocess.PIPE, text=True, check=False, env={"HOME": str(tmp_path)}
        )
    finally:
        os.close(write_end)

    assert done.returncode == 74
    assert done.stderr == "schedule_feed_recorder: the output closed before all rows printed\n"


# The child builds its fake Env before it closes descriptor 1, because an import or a file open would take the free descriptor.
CLOSED_DESCRIPTOR_CHILD = """
import os
import sys
from pathlib import Path

sys.path[:0] = [sys.argv[1], sys.argv[2]]
from schedule_feed_fakes import World
from schedule_feed_recorder import main

env = World(Path(sys.argv[3])).env()
os.close(1)
sys.exit(main(["selftest", "--dry-run"], env))
"""


def test_a_closed_stdout_descriptor_gives_exit_74(tmp_path):
    command = [
        sys.executable,
        "-c",
        CLOSED_DESCRIPTOR_CHILD,
        str(SCRIPT.parent),
        str(Path(__file__).parent),
        str(tmp_path),
    ]
    # With stdin on the null device, descriptor 1 is the lowest free descriptor, so `os.open` returns it.
    done = subprocess.run(  # noqa: S603 - the command is a fixed list built in this test
        command,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        env={"HOME": str(tmp_path)},
    )

    assert done.returncode == 74
    assert done.stderr == "schedule_feed_recorder: the output closed before all rows printed\n"


def test_both_streams_on_a_closed_pipe_give_exit_74(tmp_path):
    # The shape of `install 2>&1 | head -n 0`: stdout and stderr are one pipe whose reader is gone.
    read_end, write_end = os.pipe()
    os.close(read_end)
    command = [sys.executable, "-c", CLOSED_PIPE_CHILD, str(SCRIPT.parent), str(Path(__file__).parent), str(tmp_path)]
    try:
        done = subprocess.run(  # noqa: S603 - the command is a fixed list built in this test
            command, stdout=write_end, stderr=write_end, text=True, check=False, env={"HOME": str(tmp_path)}
        )
    finally:
        os.close(write_end)

    assert done.returncode == 74
