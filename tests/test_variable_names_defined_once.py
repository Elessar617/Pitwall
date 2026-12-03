"""AC-39: the two variable names have one definition in the code and one in the oracle script."""

from pathlib import Path

import pytest
from live_probe_checks import classify_status

ROOT = Path(__file__).resolve().parent.parent
HOLDERS = ["scripts/derive_access_literals.py", "src/pitwall/openf1/auth.py"]
CHECKS_FILE = ROOT / "scripts" / "live_probe_checks.py"
MAX_CHECKS_LINES = 780


@pytest.mark.parametrize(
    ("status", "state"),
    [
        (
            "Live unavailable — OpenF1 login failed (HTTP 401). Check OPENF1_USERNAME and OPENF1_PASSWORD.",
            "login_failed",
        ),
        ("Live unavailable — OpenF1 login failed (HTTP 500).", "login_failed"),
        ("Live unavailable — OpenF1 login failed (HTTP 401). Check OPENF1_USERNAME.", None),
    ],
)
def test_the_login_failed_pattern_keeps_its_pinned_text(status, state):
    assert classify_status(status) == state


@pytest.mark.parametrize("name", ["OPENF1_USERNAME", "OPENF1_PASSWORD"])
def test_each_variable_name_is_typed_in_exactly_two_python_files(name):
    found = sorted(
        str(path.relative_to(ROOT))
        for folder in ("src", "scripts")
        for path in (ROOT / folder).rglob("*.py")
        if name in path.read_text(encoding="utf-8")
    )

    assert found == HOLDERS


def test_the_checks_module_builds_its_pattern_from_the_two_imported_names():
    text = CHECKS_FILE.read_text(encoding="utf-8")

    assert "from pitwall.openf1.auth import" in text
    assert "USERNAME_ENV" in text
    assert "PASSWORD_ENV" in text


def test_the_checks_module_stays_within_its_line_budget():
    assert len(CHECKS_FILE.read_text(encoding="utf-8").splitlines()) <= MAX_CHECKS_LINES
