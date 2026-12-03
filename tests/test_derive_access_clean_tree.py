"""AC-41: the derive script reads tracked files only, so it also passes in a clean clone.

The folder build/ is not under git. A copy of the files that git lists has no build/ folder.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TIME_LIMIT_S = 120
LAST_LINE = "MATCH VERDICT: SUCCESS"


def _listed_files() -> list[str]:
    done = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],  # noqa: S607 - git on the PATH
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
        timeout=TIME_LIMIT_S,
    )
    return done.stdout.splitlines()


def _copy_listed_files(target: Path) -> int:
    copied = 0
    for relative in _listed_files():
        source = ROOT / relative
        # A file that git lists but that a person deleted has no content to copy.
        if not source.is_file():
            continue
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        copied += 1
    return copied


def test_the_derive_script_passes_in_a_copy_that_has_no_build_folder(tmp_path):
    copy = tmp_path / "clone"
    copied = _copy_listed_files(copy)
    env = {**os.environ, "PYTHONPATH": str(copy / "src")}

    done = subprocess.run(
        [sys.executable, "scripts/derive_access_literals.py"],
        cwd=copy,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=TIME_LIMIT_S,
    )

    lines = done.stdout.splitlines()
    assert copied > 100
    assert not (copy / "build").exists()
    assert (done.returncode, lines[-1] if lines else "") == (0, LAST_LINE), done.stdout + done.stderr
