"""The script that derives the literals of criteria 4 to 6 from the fixture (SPEC 23, criterion 33)."""

import ast
import subprocess
import sys
from pathlib import Path

import derive_feed_live_literals as script

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "derive_feed_live_literals.py"


def test_script_ends_with_match_verdict_success():
    done = subprocess.run(  # noqa: S603 - the interpreter and the script are ours
        [sys.executable, str(SCRIPT)], capture_output=True, text=True, cwd=ROOT, timeout=60, check=False
    )

    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines()[-1] == "MATCH VERDICT: SUCCESS"
    assert sum(line.startswith("OK") for line in done.stdout.splitlines()) == len(script.EXPECTED)
    assert "DIFF" not in done.stdout


def test_script_reports_a_failed_verdict_for_a_changed_pin():
    snapshot = script.read_snapshot()
    derived = script.derive_pins(snapshot)
    wrong = {**script.EXPECTED, "driver count": 21}

    lines, all_match = script.compare(wrong, derived, script.package_pins(snapshot))

    assert all_match is False
    assert sum(line.startswith("DIFF") for line in lines) == 1
    assert lines[0].startswith("DIFF driver count")


def test_derived_pins_come_from_the_fixture_and_not_from_the_package():
    source = SCRIPT.read_text(encoding="utf-8")
    derivation = ast.parse(source[: source.index("def package_pins")])

    imported: list[str] = []
    for node in ast.walk(derivation):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")

    assert imported
    assert not any(name.split(".")[0] == "pitwall" for name in imported)
