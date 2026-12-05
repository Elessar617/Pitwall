"""The script that derives the literals of SPEC 25 from the tracked fixture."""

import ast
import subprocess
import sys
from pathlib import Path

import derive_session_switch_literals as script

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "derive_session_switch_literals.py"


def test_script_ends_with_match_verdict_success():
    done = subprocess.run(  # noqa: S603 - the interpreter and the script are ours
        [sys.executable, "-I", str(SCRIPT)], capture_output=True, text=True, cwd=ROOT, timeout=60, check=False
    )

    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines()[-1] == "MATCH VERDICT: SUCCESS"
    assert sum(line.startswith("OK") for line in done.stdout.splitlines()) == len(script.EXPECTED)
    assert "DIFF" not in done.stdout


def test_script_reports_a_failed_verdict_for_a_changed_pin():
    derived = script.derive_pins(script.read_lines())
    name = "snapshot cars"
    wrong = {**script.EXPECTED, name: script.EXPECTED[name] + 1}

    lines, all_match = script.compare(wrong, derived)

    assert all_match is False
    assert sum(line.startswith("DIFF") for line in lines) == 1
    assert lines[list(wrong).index(name)].startswith(f"DIFF {name}")


def test_the_script_imports_nothing_of_pitwall():
    imported: list[str] = []
    for node in ast.walk(ast.parse(SCRIPT.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")

    assert imported
    assert not any(name.split(".")[0] == "pitwall" for name in imported)
