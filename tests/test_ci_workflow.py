"""The CI workflow runs the wheel check after the build, it keeps its gates, and it runs them on each Python version."""

import json
import re
import tomllib
from pathlib import Path

from workflow_text import split_jobs

ROOT = Path(__file__).resolve().parents[1]
CI_FILE = ROOT / ".github" / "workflows" / "ci.yml"
PYTHON_CLASSIFIER = "Programming Language :: Python :: "
STEP_START = re.compile(r"^      - ", re.MULTILINE)
# The one expression of the file. Its values stand in the file itself, so no event and no person sets them.
PYTHON_OF_THE_JOB = "UV_PYTHON: ${{ matrix.python-version }}"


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

    assert [line.strip() for line in text.splitlines() if "${{" in line] == [PYTHON_OF_THE_JOB]
    assert all("${{" not in run and "github.event" not in run for _, run in _steps())


def test_ci_runs_its_one_job_on_each_python_version():
    jobs = split_jobs(CI_FILE.read_text(encoding="utf-8"))

    assert list(jobs) == ["test"]
    # A failure on one version does not stop the jobs of the other versions.
    matrix = '    strategy:\n      fail-fast: false\n      matrix:\n        python-version: ["3.13", "3.14", "3.15"]\n'
    assert matrix in jobs["test"]
    # The variable is at the level of the job, so each step uses the version. It overrides the file .python-version.
    assert f"    env:\n      {PYTHON_OF_THE_JOB}\n    steps:\n" in jobs["test"]


def test_the_package_names_the_python_versions_that_ci_runs_and_no_other():
    matrix = re.search(r"^        python-version: (\[.+\])$", CI_FILE.read_text(encoding="utf-8"), re.MULTILINE)
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    named = [
        name.removeprefix(PYTHON_CLASSIFIER) for name in project["classifiers"] if f"{PYTHON_CLASSIFIER}3." in name
    ]

    assert matrix is not None
    assert named == json.loads(matrix.group(1))
