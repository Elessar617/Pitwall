"""Build the wheel and the source archive, install the wheel in a clean environment, and check it.

    uv run python scripts/check_wheel.py [--verbose]

The command builds both archives, checks the layout of each and the metadata, installs the wheel in a new
environment, and runs `pitwall --version`, `pitwall-f1 --version` and a demo probe from an empty folder with
a scrubbed environment. The probe shows which package ran, that the recording is inside it, and which
cache file it made. POSIX only: the script reads `<environment>/bin/`.
"""

import argparse
import json
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

from check_release_tag import PYPROJECT, read_version

ROOT = Path(__file__).resolve().parent.parent
PROBE_FILE = Path(__file__).resolve().with_name("wheel_demo_probe.py")
DIST_NAME = "pitwall-f1"
DIST_FILE_NAME = "pitwall_f1"
PACKAGE = "pitwall"
COMMANDS = ("pitwall", "pitwall-f1")
# The Python that runs this script, so each job of the CI matrix checks the wheel on its own version.
PYTHON_VERSION = f"{sys.version_info.major}.{sys.version_info.minor}"
RECORDING = f"{PACKAGE}/demo_data/1285_11291_excerpt"
RECORDING_FILES = tuple(
    f"{RECORDING}/{name}.json"
    for name in (
        "drivers",
        "intervals",
        "laps",
        "location",
        "location_all",
        "manifest",
        "pit",
        "position",
        "race_control",
        "stints",
    )
)
TRACK_FILE = f"{PACKAGE}/trackmodel/data/yas-marina-70.json"
# Both archives hold each license file, and METADATA names each. The first covers the code, the second covers the data.
LICENSE_FILES = ("LICENSE", "LICENSE-DATA.md")
SDIST_TOP_FILES = (".gitignore", *LICENSE_FILES, "README.md", "pyproject.toml", "PKG-INFO")
# The header lines of METADATA that the check pins. Each line must occur once, byte for byte.
HEADER_AUTHOR = "Author: Pitwall contributors"
HEADER_LICENSE = "License-Expression: MIT AND CC-BY-NC-SA-4.0"
REQUIRED_DEPENDENCIES = ("httpx>=0.28.1", "platformdirs>=4.10", "textual>=8.2.7")
CHECKS = (
    "wheel-layout",
    "sdist-layout",
    "metadata",
    "version-pitwall",
    "version-pitwall-f1",
    "import-path",
    "demo-rows",
    "cache-file",
    "working-folder",
)
PROBE_CHECKS = ("import-path", "demo-rows", "cache-file", "working-folder")
# Timeout of each tool step in seconds. A hung step ends the run with exit code 3.
STEP_TIMEOUT_S = {"build": 300, "venv": 60, "install": 300, "run-version": 60, "run-probe": 60}
CLEAN_PATH = "/usr/bin:/bin"
EXIT_OK, EXIT_CHECK_FAILED, EXIT_TOOL_FAILED = 0, 1, 3
MAX_REASON_CHARS = 200
EPILOG = """exit codes:
  0  all checks passed
  1  a check failed
  2  usage error
  3  a tool step failed (build, venv, install, a run, or a timeout)
"""


class CommandResult(NamedTuple):
    returncode: int
    stdout: str
    stderr: str


class Probe(NamedTuple):
    module: str
    rows: int
    db: str


class ToolError(Exception):
    """A tool did not run: the run ended with a timeout, or the program is missing."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class StepFailed(Exception):
    """A tool step failed. The run ends at once with exit code 3."""

    def __init__(self, step: str, reason: str) -> None:
        super().__init__(f"{step}: {reason}")
        self.step = step
        self.reason = reason


Runner = Callable[[Sequence[str], Path | None, Mapping[str, str] | None, float], CommandResult]


def run_command(
    args: Sequence[str], cwd: Path | None, env: Mapping[str, str] | None, timeout_s: float
) -> CommandResult:
    """Run one program with a list of arguments, no shell and a timeout. This is the only process start."""
    try:
        done = subprocess.run(  # noqa: S603 - a list of arguments from this script, with no shell
            list(args),
            cwd=cwd,
            env=None if env is None else dict(env),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"timed out after {timeout_s:g} s") from exc  # noqa: TRY003 - the reason names the limit
    except OSError as exc:
        raise ToolError(f"cannot start {args[0]}: {exc.strerror or exc}") from exc  # noqa: TRY003 - the reason names the program
    return CommandResult(done.returncode, done.stdout, done.stderr)


def _printable(text: str) -> str:
    return text if text.isprintable() else repr(text)


def _missing(required: Sequence[str], files: Sequence[str], place: str) -> list[str]:
    return [f"missing from {place}: {name}" for name in required if name not in files]


def check_wheel_names(names: Sequence[str], version: str) -> list[str]:
    """Return a finding for each missing or foreign file of the wheel. Directory entries do not count."""
    files = [name for name in names if not name.endswith("/")]
    dist_info = f"{DIST_FILE_NAME}-{version}.dist-info"
    required = (
        f"{PACKAGE}/__init__.py",
        *RECORDING_FILES,
        TRACK_FILE,
        *(f"{dist_info}/{name}" for name in ("METADATA", "WHEEL", "entry_points.txt", "RECORD")),
        *(f"{dist_info}/licenses/{name}" for name in LICENSE_FILES),
    )
    findings = _missing(required, files, "the wheel")
    allowed = (f"{PACKAGE}/", f"{dist_info}/")
    findings += [f"outside the package in the wheel: {name}" for name in files if not name.startswith(allowed)]
    return findings


def check_sdist_names(names: Sequence[str], version: str) -> list[str]:
    """Return a finding for each missing or foreign file of the source archive."""
    root = f"{DIST_FILE_NAME}-{version}"
    files = [name for name in names if not name.endswith("/")]
    relative = [name.removeprefix(f"{root}/") for name in files if name.startswith(f"{root}/")]
    required = ("PKG-INFO", "pyproject.toml", "README.md", *LICENSE_FILES, f"src/{PACKAGE}/__init__.py")
    required += tuple(f"src/{name}" for name in (*RECORDING_FILES, TRACK_FILE))
    findings = _missing(required, relative, "the source archive")
    findings += [
        f"outside the root folder {root}/ in the source archive: {name}"
        for name in files
        if not name.startswith(f"{root}/")
    ]
    findings += [
        f"not allowed in the source archive: {name}"
        for name in relative
        if name not in SDIST_TOP_FILES and not name.startswith(f"src/{PACKAGE}/")
    ]
    return findings


def check_metadata_text(text: str, version: str) -> list[str]:
    """Return a finding for each wrong or missing header line of METADATA. The body of the text is not read."""
    header = text.split("\n\n", 1)[0].splitlines()
    required = (
        f"Name: {DIST_NAME}",
        f"Version: {version}",
        HEADER_AUTHOR,
        HEADER_LICENSE,
        *(f"License-File: {name}" for name in LICENSE_FILES),
        *(f"Requires-Dist: {requirement}" for requirement in REQUIRED_DEPENDENCIES),
    )
    findings = [f"metadata has no line: {line}" for line in required if line not in header]
    findings += [
        f"metadata holds a line that must not be there: {line}" for line in header if line.startswith("Author-email")
    ]
    return findings


def check_version_output(text: str, version: str) -> list[str]:
    """Return a finding when the output of `--version` is not the one line `pitwall <version>`."""
    expected = f"pitwall {version}"
    if text == f"{expected}\n":
        return []
    return [f"expected {expected!r} as the only line, got {text[:MAX_REASON_CHARS]!r}"]


def parse_probe_line(text: str) -> tuple[Probe | None, list[str]]:
    """Read the one JSON line of the probe. Return the probe, or None with the finding."""
    lines = text.splitlines()
    if len(lines) != 1:
        return None, [f"the probe printed {len(lines)} lines, not one"]
    try:
        data = json.loads(lines[0])
    except ValueError:
        return None, ["the line of the probe is not JSON"]
    if not isinstance(data, dict) or set(data) != {"module", "rows", "db"}:
        return None, ["the line of the probe is not an object with the keys module, rows and db"]
    module, rows, db = data["module"], data["rows"], data["db"]
    if not (isinstance(module, str) and isinstance(db, str) and isinstance(rows, int) and not isinstance(rows, bool)):
        return None, ["the line of the probe has a value of the wrong type"]
    return Probe(module, rows, db), []


def _inside(path: str, folder: Path) -> bool:
    return Path(path).resolve().is_relative_to(folder.resolve())


def check_probe(probe: Probe, venv: Path, home: Path, cwd_entries: Sequence[str]) -> list[str]:
    """Return findings of the form `<check>: <reason>` for the result of the demo probe."""
    findings = []
    if not _inside(probe.module, venv):
        findings.append(f"import-path: pitwall came from {_printable(probe.module)}, not from the new environment")
    if probe.rows < 1:
        findings.append(f"demo-rows: the live table had {probe.rows} rows")
    if not (Path(probe.db).is_file() and _inside(probe.db, home)):
        findings.append(f"cache-file: no cache file at {_printable(probe.db)} below the home folder of the run")
    if cwd_entries:
        findings.append(f"working-folder: the run left {len(cwd_entries)} entries in the empty folder")
    return findings


def _last_line(text: str) -> str:
    lines = [line for line in text.splitlines() if line.strip()]
    return _printable(lines[-1])[:MAX_REASON_CHARS] if lines else "no output"


def _run_step(
    runner: Runner, step: str, args: Sequence[str], cwd: Path, env: Mapping[str, str] | None
) -> CommandResult:
    try:
        result = runner(args, cwd, env, STEP_TIMEOUT_S[step])
    except ToolError as exc:
        raise StepFailed(step, exc.reason) from exc
    if result.returncode != 0:
        raise StepFailed(step, f"exit code {result.returncode}: {_last_line(result.stderr or result.stdout)}")
    return result


def _read_archives(dist: Path) -> tuple[list[str], str, list[str]]:
    """Return the wheel names, the METADATA text and the source archive names of the one build in `dist`."""
    wheels, sdists = sorted(dist.glob("*.whl")), sorted(dist.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        raise StepFailed("build", f"expected one wheel and one source archive, found {len(wheels)} and {len(sdists)}")
    try:
        with zipfile.ZipFile(wheels[0]) as wheel:
            names = wheel.namelist()
            metadata = next((wheel.read(name).decode() for name in names if name.endswith(".dist-info/METADATA")), "")
        with tarfile.open(sdists[0]) as sdist:
            sdist_names = [member.name for member in sdist.getmembers() if member.isfile()]
    except (zipfile.BadZipFile, tarfile.TarError, OSError, UnicodeDecodeError) as exc:
        raise StepFailed("build", f"cannot read an archive: {type(exc).__name__}") from exc
    return names, metadata, sdist_names


def _install(runner: Runner, work: Path, wheel: Path) -> Path:
    venv = work / "venv"
    _run_step(runner, "venv", ["uv", "venv", "--python", PYTHON_VERSION, str(venv)], ROOT, None)
    _run_step(
        runner, "install", ["uv", "pip", "install", "--python", str(venv / "bin" / "python"), str(wheel)], ROOT, None
    )
    return venv


def _clean_runs(runner: Runner, venv: Path, work: Path) -> tuple[dict[str, str], str, Path, list[str]]:
    """Run both commands and the probe from an empty folder. Return their output, the home folder and the entries left in the empty folder."""
    cwd, home = work / "cwd", work / "home"
    cwd.mkdir()
    home.mkdir()
    env = {"PATH": CLEAN_PATH, "HOME": str(home)}
    versions = {
        command: _run_step(runner, "run-version", [str(venv / "bin" / command), "--version"], cwd, env).stdout
        for command in COMMANDS
    }
    probe_args = [str(venv / "bin" / "python"), "-I", str(PROBE_FILE)]
    probe_text = _run_step(runner, "run-probe", probe_args, cwd, env).stdout
    return versions, probe_text, home, sorted(path.name for path in cwd.iterdir())


def _project_version(pyproject: Path) -> str:
    version = read_version(pyproject)
    if version is None:
        raise StepFailed("build", "cannot read the version from pyproject.toml")
    return version


def run_checks(runner: Runner, work: Path, version: str) -> list[tuple[str, list[str]]]:
    """Run every tool step, then return the findings of each check in the order of CHECKS."""
    dist = work / "dist"
    _run_step(runner, "build", ["uv", "build", "--out-dir", str(dist)], ROOT, None)
    wheel_names, metadata, sdist_names = _read_archives(dist)
    venv = _install(runner, work, next(dist.glob("*.whl")))
    versions, probe_text, home, entries = _clean_runs(runner, venv, work)
    probe, parse_findings = parse_probe_line(probe_text)
    if probe is None:
        raise StepFailed("run-probe", parse_findings[0])
    probe_findings = check_probe(probe, venv, home, entries)
    results = {
        "wheel-layout": check_wheel_names(wheel_names, version),
        "sdist-layout": check_sdist_names(sdist_names, version),
        "metadata": check_metadata_text(metadata, version),
        "version-pitwall": check_version_output(versions["pitwall"], version),
        "version-pitwall-f1": check_version_output(versions["pitwall-f1"], version),
    }
    for check in PROBE_CHECKS:
        results[check] = [line.removeprefix(f"{check}: ") for line in probe_findings if line.startswith(f"{check}: ")]
    return [(check, results[check]) for check in CHECKS]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check_wheel.py",
        description=(
            "Build the wheel and the source archive, install the wheel in a clean environment, "
            "and check the version and the demo."
        ),
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--verbose", action="store_true", help="Print one line on stderr for each check that passes.")
    return parser


def _report(results: Sequence[tuple[str, list[str]]], verbose: bool) -> int:
    failed = False
    for check, findings in results:
        if not findings:
            if verbose:
                sys.stderr.write(f"check_wheel: {check} ok\n")
            continue
        failed = True
        sys.stderr.writelines(f"check_wheel: FAIL {check}: {finding}\n" for finding in findings)
    return EXIT_CHECK_FAILED if failed else EXIT_OK


def main(argv: Sequence[str] | None = None, *, runner: Runner = run_command, pyproject: Path = PYPROJECT) -> int:
    args = build_parser().parse_args(argv)
    try:
        version = _project_version(pyproject)
        with tempfile.TemporaryDirectory(prefix="check_wheel_") as work:
            results = run_checks(runner, Path(work), version)
    except StepFailed as exc:
        sys.stderr.write(f"check_wheel: tool step failed: {exc.step}: {exc.reason}\n")
        return EXIT_TOOL_FAILED
    return _report(results, args.verbose)


if __name__ == "__main__":
    sys.exit(main())
