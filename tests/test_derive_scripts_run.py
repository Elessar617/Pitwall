"""The four derive scripts run offline against the tracked recording and end with a success verdict."""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TIME_LIMIT_S = 120
SUCCESS_LINE = "MATCH VERDICT: SUCCESS"
SCRIPTS = [
    "derive_game_literals.py",
    "derive_live_literals.py",
    "derive_map_literals.py",
    "derive_view_literals.py",
]


@pytest.mark.parametrize("name", SCRIPTS)
def test_derive_script_exits_zero_and_prints_the_success_verdict_last(name):
    done = subprocess.run(  # noqa: S603 - the command is this interpreter and a tracked script
        [sys.executable, str(ROOT / "scripts" / name)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=TIME_LIMIT_S,
    )

    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines()[-1] == SUCCESS_LINE
    assert done.stderr == ""
