"""The CI workflow runs the wheel check after the build, and it keeps its gates."""

import re
from pathlib import Path

CI_FILE = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci.yml"
STEP_START = re.compile(r"^      - ", re.MULTILINE)


def _steps() -> list[tuple[str, str]]:
    """Return (name, run command) of each step of the file. A step with no name or no command gets an empty text."""
    blocks = STEP_START.split(CI_FILE.read_text(encoding="utf-8"))[1:]
    steps = []
    for block in blocks:
        name = re.search(r"name: (.+)", block)
        run = re.search(r"^\s*run: (.+)$", block, re.MULTILINE)
        steps.append((name.group(1).strip() if name else "", run.group(1).strip() if run else ""))
    return steps


def test_ci_runs_the_wheel_check_after_the_build_step():
    steps = _steps()
    names = [name for name, _ in steps]

    assert "Wheel check" in names
    assert "Build distribution" in names
    assert names.index("Wheel check") > names.index("Build distribution")
    assert steps[names.index("Wheel check")][1] == "uv run python scripts/check_wheel.py --verbose"


def test_ci_keeps_the_coverage_test_step():
    commands = [run for _, run in _steps()]

    assert "uv run pytest -W error --cov=pitwall --cov-report=term" in commands
    assert "uv run ruff check ." in commands
    assert "uv run ruff format --check ." in commands
    assert "uv run ty check" in commands
    assert "uv build" in commands


def test_ci_has_no_event_expression_in_a_run_command():
    text = CI_FILE.read_text(encoding="utf-8")

    assert "${{" not in text
    assert all("github.event" not in run for _, run in _steps())
