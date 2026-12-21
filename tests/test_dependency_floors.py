"""The lock file has no release that the audit found vulnerable, and each floor in pyproject.toml is a tested release."""

import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "uv.lock"
# The first release without the advisory (ship/docs/2026-12-03-dependency-audit.md).
FIRST_FIXED = {
    "anyio": (4, 14, 2),
    "certifi": (2026, 10, 18),
    "mkdocs-material": (9, 7, 7),
    "pymdown-extensions": (11, 0, 1),
    "urllib3": (2, 8, 0),
}


def release(version: str) -> tuple[int, ...]:
    """Return three numbers or more, so that 4.10 and 4.10.0 are the same release (PEP 440)."""
    numbers = tuple(int(part) for part in version.split("."))
    return numbers + (0,) * (3 - len(numbers))


def locked_release(name: str) -> tuple[int, ...]:
    packages = tomllib.loads(LOCK.read_text(encoding="utf-8"))["package"]
    (version,) = [package["version"] for package in packages if package["name"] == name]
    return release(version)


@pytest.mark.parametrize("name", sorted(FIRST_FIXED))
def test_the_locked_release_is_not_older_than_the_first_fixed_release(name: str) -> None:
    assert locked_release(name) >= FIRST_FIXED[name]


def test_each_floor_of_a_dependency_is_the_release_that_the_tests_use() -> None:
    # A lock update of one of these packages also changes pyproject.toml, scripts/check_wheel.py
    # and tests/test_check_wheel.py, so one commit holds the four files.
    dependencies = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    floors = {name: release(floor) for name, floor in (line.split(">=") for line in dependencies)}

    assert floors
    assert floors == {name: locked_release(name) for name in floors}
