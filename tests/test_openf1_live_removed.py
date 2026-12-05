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


LOGIN_NAMES = (b"OPENF1_USERNAME", b"OPENF1_PASSWORD")
SRC_PACKAGE = ROOT / "src" / "pitwall"


def scan_for_names(folder: Path, names: tuple[bytes, ...]) -> tuple[set[Path], list[Path]]:
    """Return the regular files under the folder that the scan read, and those that name one of the names."""
    # The scan reads each file except a .pyc file in a __pycache__ folder: a source file there still counts.
    scanned = {
        path
        for path in folder.rglob("*")
        if path.is_file() and not (path.suffix == ".pyc" and "__pycache__" in path.relative_to(folder).parts)
    }
    hits = sorted(path for path in scanned if any(name in path.read_bytes() for name in names))
    return scanned, hits


def test_no_file_in_src_names_a_login_variable():
    _, hits = scan_for_names(SRC_PACKAGE, LOGIN_NAMES)

    assert hits == []


def test_the_login_scan_reads_every_file_and_finds_a_planted_name(tmp_path):
    (tmp_path / "deep").mkdir()
    (tmp_path / "deep" / "data.json").write_text('{"x": "OPENF1_PASSWORD"}', encoding="utf-8")
    (tmp_path / "plain.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "compiled.pyc").write_bytes(b"OPENF1_USERNAME")

    scanned, hits = scan_for_names(tmp_path, LOGIN_NAMES)
    real_scanned, _ = scan_for_names(SRC_PACKAGE, LOGIN_NAMES)

    assert hits == [tmp_path / "deep" / "data.json"]
    assert scanned == {tmp_path / "deep" / "data.json", tmp_path / "plain.py"}
    assert {SRC_PACKAGE / "config.py", SRC_PACKAGE / "cli.py"} <= real_scanned


def test_the_login_scan_reads_source_in_a_pycache_folder(tmp_path):
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "hidden.py").write_text("OPENF1_USERNAME = 1\n", encoding="utf-8")
    (tmp_path / "__pycache__" / "compiled.pyc").write_bytes(b"OPENF1_USERNAME")

    scanned, hits = scan_for_names(tmp_path, LOGIN_NAMES)

    assert hits == [tmp_path / "__pycache__" / "hidden.py"]
    assert scanned == {tmp_path / "__pycache__" / "hidden.py"}
