"""Guards: the OpenF1 live path stays removed. Each test fails while a removed file or name exists."""

import importlib
import importlib.util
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
REMOVED_MODULES = ("auth", "pacer", "live", "client")
REMOVED_EXPORTS = (
    "BASE_URL",
    "MAX_RETRIES",
    "OpenF1Client",
    "build_query",
    "CredentialsError",
    "OpenF1Credentials",
    "credentials_from_env",
    "LiveSource",
    "OpenF1RateLimitedError",
    "OpenF1NetworkError",
    "OpenF1UnexpectedError",
    "OpenF1HttpError",
    "OpenF1AccessDeniedError",
    "OpenF1LoginError",
    "Session",
    "parse_sessions",
)


@pytest.mark.parametrize("name", LIVE_PROBE_SCRIPTS)
def test_the_ten_live_probe_scripts_are_gone(name):
    assert not (ROOT / "scripts" / f"{name}.py").exists()


def test_the_type_checker_include_list_names_no_removed_script():
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    include = pyproject["tool"]["ty"]["src"]["include"]

    assert [path for path in include if Path(path).stem in LIVE_PROBE_SCRIPTS] == []


@pytest.mark.parametrize("name", REMOVED_MODULES)
def test_the_four_modules_are_gone(name):
    assert importlib.util.find_spec(f"pitwall.openf1.{name}") is None


def test_the_package_exports_none_of_their_names():
    package = importlib.import_module("pitwall.openf1")

    assert set(REMOVED_EXPORTS) & set(package.__all__) == set()
    assert [name for name in package.__all__ if not hasattr(package, name)] == []


def test_the_errors_module_holds_three_classes():
    errors = importlib.import_module("pitwall.openf1.errors")
    public = {
        name
        for name, value in vars(errors).items()
        if isinstance(value, type) and value.__module__ == errors.__name__ and not name.startswith("_")
    }

    assert public == {"OpenF1Error", "ReplayDataError", "OpenF1DataError"}


def test_the_models_module_has_no_session():
    models = importlib.import_module("pitwall.openf1.models")

    assert not hasattr(models, "Session")
    assert not hasattr(models, "parse_sessions")
