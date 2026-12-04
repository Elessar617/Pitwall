"""The lock file holds no release that the recorded dependency audit found vulnerable."""

import tomllib
from pathlib import Path

import pytest

LOCK = Path(__file__).resolve().parents[1] / "uv.lock"
# The first release without the advisory (ship/docs/2026-12-03-dependency-audit.md).
FIRST_FIXED = {"anyio": (4, 14, 2), "certifi": (2026, 10, 18), "urllib3": (2, 8, 0)}


def locked_release(name: str) -> tuple[int, ...]:
    packages = tomllib.loads(LOCK.read_text(encoding="utf-8"))["package"]
    (version,) = [package["version"] for package in packages if package["name"] == name]
    return tuple(int(part) for part in version.split("."))


@pytest.mark.parametrize("name", sorted(FIRST_FIXED))
def test_the_locked_release_is_not_older_than_the_first_fixed_release(name: str) -> None:
    assert locked_release(name) >= FIRST_FIXED[name]
