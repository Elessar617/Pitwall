"""Guards: the OpenF1 live path stays removed. Each test fails while a removed file or name exists."""

import importlib
import importlib.util
import subprocess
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
SRC_ROOT = ROOT / "src"
SRC_PACKAGE = SRC_ROOT / "pitwall"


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
    _, hits = scan_for_names(SRC_ROOT, LOGIN_NAMES)

    assert hits == []


def test_the_login_scan_reads_every_file_and_finds_a_planted_name(tmp_path):
    (tmp_path / "deep").mkdir()
    (tmp_path / "deep" / "data.json").write_text('{"x": "OPENF1_PASSWORD"}', encoding="utf-8")
    (tmp_path / "plain.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "compiled.pyc").write_bytes(b"OPENF1_USERNAME")

    scanned, hits = scan_for_names(tmp_path, LOGIN_NAMES)
    real_scanned, _ = scan_for_names(SRC_ROOT, LOGIN_NAMES)

    assert hits == [tmp_path / "deep" / "data.json"]
    assert scanned == {tmp_path / "deep" / "data.json", tmp_path / "plain.py"}
    assert {SRC_PACKAGE / "config.py", SRC_PACKAGE / "cli.py", SRC_ROOT / "README.md"} <= real_scanned


def test_the_login_scan_reads_source_in_a_pycache_folder(tmp_path):
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "hidden.py").write_text("OPENF1_USERNAME = 1\n", encoding="utf-8")
    (tmp_path / "__pycache__" / "compiled.pyc").write_bytes(b"OPENF1_USERNAME")

    scanned, hits = scan_for_names(tmp_path, LOGIN_NAMES)

    assert hits == [tmp_path / "__pycache__" / "hidden.py"]
    assert scanned == {tmp_path / "__pycache__" / "hidden.py"}


def _git(repo: Path, *args: str) -> str:
    """Run git in the repository and return its output."""
    done = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)  # noqa: S603, S607 - fixed git arguments, git comes from the PATH of the developer
    return done.stdout


def tracked_compiled_files(repo: Path) -> list[str]:
    """Return the names under src of the repository that git tracks and that end in .pyc or .pyo."""
    return [name for name in _git(repo, "ls-files", "-z", "--", "src").split("\0") if name.endswith((".pyc", ".pyo"))]


def test_git_tracks_no_compiled_file_under_src():
    assert tracked_compiled_files(ROOT) == []


def test_a_tracked_compiled_file_is_found_in_a_temp_repo(tmp_path):
    _git(tmp_path, "init", "-q")
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "kept.pyc").write_bytes(b"x")
    (tmp_path / "src" / "pkg" / "loose.pyo").write_bytes(b"x")
    (tmp_path / "src" / "pkg" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    assert tracked_compiled_files(tmp_path) == []

    _git(tmp_path, "add", "-f", "src/pkg/kept.pyc", "src/pkg/mod.py")

    assert tracked_compiled_files(tmp_path) == ["src/pkg/kept.pyc"]
