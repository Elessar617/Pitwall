"""The five derive scripts run offline against the tracked recording, and each one reports a mismatch."""

import importlib
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

import pytest

ROOT = Path(__file__).resolve().parents[1]
TIME_LIMIT_S = 120
SUCCESS_LINE = "MATCH VERDICT: SUCCESS"
FAILED_LINE = "MATCH VERDICT: FAILED"


class Case(NamedTuple):
    """One derive script, its last stdout line for each verdict, and the data file that the seeded copy halves."""

    name: str
    success_line: str
    failed_line: str
    seeded_file: str


# Each seeded file feeds one or more pinned values of its script. The tower script adds a note to its verdict line.
CASES = [
    Case("derive_game_literals.py", SUCCESS_LINE, FAILED_LINE, "stints.json"),
    Case("derive_live_literals.py", SUCCESS_LINE, FAILED_LINE, "location.json"),
    Case("derive_map_literals.py", SUCCESS_LINE, FAILED_LINE, "location.json"),
    Case(
        "derive_tower_literals.py",
        f"{SUCCESS_LINE} (Printed rows EXACTLY match the SPEC AC-7 table)",
        f"{FAILED_LINE} (Printed rows do NOT match the SPEC AC-7 table)",
        "position.json",
    ),
    Case("derive_view_literals.py", SUCCESS_LINE, FAILED_LINE, "location_all.json"),
]
CASE_IDS = [case.name for case in CASES]
# Python removes each `assert` statement under `-O`. A check must stay a check in that mode.
INTERPRETER_FLAGS = [(), ("-O",)]


def _seeded_copy(case: Case, tmp_path: Path) -> Path:
    """Copy one script and the recording into tmp_path, then halve one data file. Return the script copy."""
    module = importlib.import_module(case.name.removesuffix(".py"))
    excerpt = module.EXCERPT_DIR.relative_to(module.REPO_ROOT)
    script = tmp_path / "scripts" / case.name
    script.parent.mkdir()
    shutil.copy(ROOT / "scripts" / case.name, script)
    shutil.copytree(module.EXCERPT_DIR, tmp_path / excerpt)
    seeded = tmp_path / excerpt / case.seeded_file
    records = json.loads(seeded.read_text(encoding="utf-8"))
    seeded.write_text(json.dumps(records[: len(records) // 2]), encoding="utf-8")
    return script


@pytest.mark.parametrize("case", CASES, ids=CASE_IDS)
def test_derive_script_exits_zero_and_prints_the_success_verdict_last(case):
    done = subprocess.run(  # noqa: S603 - the command is this interpreter and a tracked script
        [sys.executable, str(ROOT / "scripts" / case.name)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=TIME_LIMIT_S,
    )

    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines()[-1] == case.success_line
    assert done.stderr == ""


@pytest.mark.parametrize("flags", INTERPRETER_FLAGS, ids=["plain", "optimized"])
@pytest.mark.parametrize("case", CASES, ids=CASE_IDS)
def test_derive_script_exits_one_and_prints_the_failed_verdict_last_when_the_data_differs(case, flags, tmp_path):
    script = _seeded_copy(case, tmp_path)

    done = subprocess.run(  # noqa: S603 - the command is this interpreter and a copy of a tracked script
        [sys.executable, *flags, str(script)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=TIME_LIMIT_S,
    )

    assert done.returncode == 1, done.stdout[-400:]
    assert done.stdout.splitlines()[-1] == case.failed_line
