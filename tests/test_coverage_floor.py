"""The coverage floor is set in pyproject.toml and the CI test step applies it."""

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIN_FLOOR = 90


def test_pyproject_sets_a_coverage_floor_of_at_least_90():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    floor = config.get("tool", {}).get("coverage", {}).get("report", {}).get("fail_under")

    assert floor is not None, "pyproject.toml has no [tool.coverage.report] fail_under"
    assert floor >= MIN_FLOOR


def test_ci_test_step_measures_coverage_of_pitwall():
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    test_steps = [line for line in workflow.splitlines() if "run: uv run pytest" in line]

    assert len(test_steps) == 1
    assert "--cov=pitwall" in test_steps[0]
