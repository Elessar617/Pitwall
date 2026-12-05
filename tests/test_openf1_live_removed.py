"""Guards: the OpenF1 live path stays removed. Each test fails while a removed file or name exists."""

import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LIVE_PROBE_SCRIPTS = (
    "live_probe",
    "schedule_live_probe",
    "live_probe_checks",
    "derive_access_literals",
    "live_probe_ledger",
    "live_probe_keychain",
    "derive_live_literals",
    "check_openf1_login",
    "live_probe_refusals",
    "live_probe_report",
)


@pytest.mark.parametrize("name", LIVE_PROBE_SCRIPTS)
def test_the_ten_live_probe_scripts_are_gone(name):
    assert not (ROOT / "scripts" / f"{name}.py").exists()


def test_the_type_checker_include_list_names_no_removed_script():
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    include = pyproject["tool"]["ty"]["src"]["include"]

    assert [path for path in include if Path(path).stem in LIVE_PROBE_SCRIPTS] == []
