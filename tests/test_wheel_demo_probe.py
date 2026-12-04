"""scripts/wheel_demo_probe.py runs the packaged demo without a terminal and prints one JSON line.

The probe runs in the checkout here. The wheel check runs the same file inside a new environment.
"""

import json
import subprocess
import sys
from pathlib import Path

PROBE = Path(__file__).resolve().parents[1] / "scripts" / "wheel_demo_probe.py"
# The probe waits for the rows of the demo. The limit ends a hung run with a failed test.
TIMEOUT_S = 60


def _run_probe(extra_args, home):
    # The environment holds only what the process needs, so that nothing writes below the real home folder.
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin"}
    return subprocess.run(  # noqa: S603 - a fixed list: this Python, the probe file and a temporary path
        [sys.executable, "-I", str(PROBE), *extra_args],
        capture_output=True,
        text=True,
        timeout=TIMEOUT_S,
        env=env,
        check=False,
    )


def test_the_probe_prints_one_json_line_in_the_checkout(tmp_path):
    db = tmp_path / "cache.db"

    result = _run_probe(["--db-path", str(db)], tmp_path / "home")

    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert len(lines) == 1
    line = json.loads(lines[0])
    assert set(line) == {"module", "rows", "db"}
    assert line["rows"] >= 1
    assert line["db"] == str(db)
    assert db.is_file()


def test_the_probe_without_db_path_uses_the_default_cache_path(tmp_path):
    home = tmp_path / "home"
    home.mkdir()

    result = _run_probe([], home)

    assert result.returncode == 0, result.stderr
    line = json.loads(result.stdout)
    db = Path(line["db"])
    assert db.name == "pitwall.db"
    assert db.is_file()
    assert db.is_relative_to(home)
