"""check_wheel.main through a fake runner: exit codes, output, timeouts and the clean runs.

The fake runner is the second implementation of the runner seam. It writes the archives that a build would write
and prints what an installed package would print. No test starts a process or builds a wheel.
"""

import base64
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile
from pathlib import Path
from typing import NamedTuple

import pytest
from check_wheel import CommandResult, ToolError, main, run_command
from test_check_wheel import METADATA_TEXT, SDIST_NAMES, VERSION, WHEEL_NAMES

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
STEPS = ("build", "venv", "install", "run-version", "run-version", "run-probe")
TIMEOUTS = {"build": 300, "venv": 60, "install": 300, "run-version": 60, "run-probe": 60}
ROOT = Path(__file__).resolve().parents[1]


class Call(NamedTuple):
    step: str
    args: list[str]
    cwd: Path | None
    env: dict[str, str] | None
    timeout_s: float
    cwd_entries: list[str] | None


def _step_of(args):
    if args[0] == "uv":
        return {"build": "build", "venv": "venv", "pip": "install"}[args[1]]
    return "run-probe" if args[1:2] == ["-I"] else "run-version"


def good_probe(venv: Path, home: Path) -> dict:
    return {
        "module": str(venv / "lib/python3.13/site-packages/pitwall/__init__.py"),
        "rows": 22,
        "db": str(home / ".cache" / "pitwall" / "pitwall.db"),
    }


def record_of(files: list[tuple[str, bytes]]) -> bytes:
    """Return the text of the file RECORD: one line for each file of the wheel, and no values for RECORD itself."""
    sums = [base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=") for _, data in files]
    lines = [
        f"{name},,\n" if name.endswith("/RECORD") else f"{name},sha256={checksum},{len(data)}\n"
        for (name, data), checksum in zip(files, sums, strict=True)
    ]
    return "".join(lines).encode()


class FakeRunner:
    """Answer each command like a good build and a good install, with one change that a test asks for."""

    def __init__(self, *, wheel_names=WHEEL_NAMES, sdist_names=SDIST_NAMES, metadata=METADATA_TEXT, **options):
        self.wheel_names, self.sdist_names, self.metadata = wheel_names, sdist_names, metadata
        self.version, self.compression = options.get("version", VERSION), options.get("compression", zipfile.ZIP_STORED)
        # The content of single files by their names, and the type of each entry of the source archive that is no file.
        self.contents, self.odd_entries = options.get("contents", {}), options.get("odd_entries", {})
        self.version_outputs = options.get("version_outputs", {})
        self.probe = options.get("probe", good_probe)
        self.litter = options.get("litter", False)
        self.fail_step, self.timeout_step = options.get("fail_step"), options.get("timeout_step")
        self.calls: list[Call] = []

    def __call__(self, args, cwd, env, timeout_s):
        step = _step_of(list(args))
        entries = sorted(os.listdir(cwd)) if cwd is not None and cwd.is_dir() else None
        self.calls.append(Call(step, list(args), cwd, env, timeout_s, entries))
        if step == self.timeout_step:
            raise ToolError("timed out after the limit")  # noqa: TRY003 - a short fixed reason of the fake
        if step == self.fail_step:
            return CommandResult(1, "", "boom\n")
        return CommandResult(0, getattr(self, "_" + step.replace("-", "_"))(list(args), cwd, env), "")

    def _content(self, name):
        text = self.metadata if name.endswith(("/METADATA", "/PKG-INFO")) else ""
        return self.contents.get(name, text.encode())

    def _build(self, args, cwd, env):
        out = Path(args[args.index("--out-dir") + 1])
        out.mkdir(parents=True, exist_ok=True)
        files = [(name, self._content(name)) for name in self.wheel_names]
        with zipfile.ZipFile(out / f"pitwall_f1-{self.version}-py3-none-any.whl", "w", self.compression) as wheel:
            for name, data in files:
                wheel.writestr(name, record_of(files) if name.endswith("/RECORD") else data)
        with tarfile.open(out / f"pitwall_f1-{self.version}.tar.gz", "w:gz") as sdist:
            for name in self.sdist_names:
                data = self._content(name)
                member = tarfile.TarInfo(name)
                member.size = len(data)
                sdist.addfile(member, io.BytesIO(data))
            for name, kind in self.odd_entries.items():
                member = tarfile.TarInfo(name)
                member.type, member.linkname = kind, "elsewhere"
                sdist.addfile(member)
        return ""

    def _venv(self, args, cwd, env):
        return ""

    def _install(self, args, cwd, env):
        return ""

    def _run_version(self, args, cwd, env):
        return self.version_outputs.get(Path(args[0]).name, f"pitwall {VERSION}\n")

    def _run_probe(self, args, cwd, env):
        venv, home = Path(args[0]).parent.parent, Path(env["HOME"])
        line = self.probe(venv, home)
        # The app makes the cache file at the default path of HOME. A case that names another path has no file.
        db = Path(good_probe(venv, home)["db"])
        if line["db"] == str(db):
            db.parent.mkdir(parents=True, exist_ok=True)
            db.write_text("")
        if self.litter:
            (cwd / "stray.db").write_text("")
        return json.dumps(line) + "\n"


def _run(capsys, argv=(), **options):
    runner = FakeRunner(**options)
    # The project file holds the version of the fake archives. A new version of this project thus changes no result here.
    with tempfile.TemporaryDirectory() as folder:
        project = Path(folder) / "pyproject.toml"
        project.write_text(f'[project]\nversion = "{VERSION}"\n', encoding="utf-8")
        code = main(list(argv), runner=runner, pyproject=project)
    captured = capsys.readouterr()
    return code, captured.out, captured.err, runner


def test_help_lists_the_four_exit_codes_and_the_option(capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "200")

    with pytest.raises(SystemExit) as exc_info:
        main(["--help"], runner=FakeRunner())

    out = capsys.readouterr().out
    assert exc_info.value.code == 0
    assert (
        "Build the wheel and the source archive, install the wheel in a clean environment, "
        "and check the version and the demo."
    ) in out
    assert "Print one line on stderr for each check that passes." in " ".join(out.split())
    assert (
        "exit codes:\n"
        "  0  all checks passed\n"
        "  1  a check failed\n"
        "  2  usage error\n"
        "  3  a tool step failed (build, read, venv, install, a run, or a timeout)\n"
    ) in out
    assert "--dist DIR Check only the two archives in DIR. Build, install and start nothing." in " ".join(out.split())


def test_success_prints_nothing(capsys):
    code, out, err, _ = _run(capsys)

    assert (code, out, err) == (0, "", "")


def test_verbose_names_each_check_on_stderr(capsys):
    code, out, err, _ = _run(capsys, ["--verbose"])

    assert code == 0
    assert out == ""
    assert err.splitlines() == [f"check_wheel: {check} ok" for check in CHECKS]


def _broken_wheel_names():
    return {"wheel_names": [name for name in WHEEL_NAMES if not name.endswith("/pit.json")]}


BREAKS = {
    "wheel-layout": _broken_wheel_names(),
    "sdist-layout": {"sdist_names": [*SDIST_NAMES, "pitwall_f1-0.4.0/CLAUDE.md"]},
    "metadata": {"metadata": METADATA_TEXT.replace("Name: pitwall-f1", "Name: pitwall")},
    "version-pitwall": {"version_outputs": {"pitwall": "pitwall 0.0.0\n"}},
    "version-pitwall-f1": {"version_outputs": {"pitwall-f1": "pitwall 0.0.0\n"}},
    "import-path": {"probe": lambda venv, home: {**good_probe(venv, home), "module": "/elsewhere/pitwall/__init__.py"}},
    "demo-rows": {"probe": lambda venv, home: {**good_probe(venv, home), "rows": 0}},
    "cache-file": {"probe": lambda venv, home: {**good_probe(venv, home), "db": str(home / "missing.db")}},
    "working-folder": {"litter": True},
}


# The full reason of each failure line, as a pattern. Only the cache file has a path of the temporary folder.
REASONS = {
    "wheel-layout": r"missing from the wheel: pitwall/demo_data/1285_11291_excerpt/pit\.json",
    "sdist-layout": r"not allowed in the source archive: CLAUDE\.md",
    "metadata": r"metadata has no line: Name: pitwall-f1",
    "version-pitwall": r"expected 'pitwall 0\.4\.0' as the only line, got 'pitwall 0\.0\.0\\n'",
    "version-pitwall-f1": r"expected 'pitwall 0\.4\.0' as the only line, got 'pitwall 0\.0\.0\\n'",
    "import-path": r"pitwall came from /elsewhere/pitwall/__init__\.py, not from the new environment",
    "demo-rows": r"the live table had 0 rows",
    "cache-file": r"no cache file at /\S+/home/missing\.db below the home folder of the run",
    "working-folder": r"the run left 1 entries in the empty folder",
}


@pytest.mark.parametrize("check", CHECKS)
def test_a_failed_check_exits_1_names_it_and_runs_the_other_checks(capsys, check):
    code, out, err, runner = _run(capsys, **BREAKS[check])

    assert code == 1
    assert out == ""
    assert re.fullmatch(f"check_wheel: FAIL {check}: {REASONS[check]}\n", err)
    assert [call.step for call in runner.calls] == list(STEPS)


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(None, id="missing"),
        pytest.param("not toml [", id="not-toml"),
        pytest.param("[tool]\n", id="no-project"),
        pytest.param('project = "x"\n', id="project-not-a-table"),
        pytest.param("[project]\nversion = 4\n", id="version-not-a-string"),
        pytest.param("x = " + "[" * 5000 + "]" * 5000, id="nested-too-deep"),
    ],
)
def test_a_version_that_cannot_be_read_exits_3_and_runs_nothing(capsys, tmp_path, text):
    path = tmp_path / "pyproject.toml"
    if text is not None:
        path.write_text(text, encoding="utf-8")
    runner = FakeRunner()

    code = main([], runner=runner, pyproject=path)

    captured = capsys.readouterr()
    assert (code, captured.out) == (3, "")
    assert captured.err == "check_wheel: tool step failed: read: cannot read the version from pyproject.toml\n"
    assert runner.calls == []


def test_the_default_version_is_the_version_of_this_project(capsys):
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]

    main([], runner=FakeRunner(version=version, version_outputs={"pitwall": "pitwall 0.0.0\n"}))

    assert f"FAIL version-pitwall: expected 'pitwall {version}' as the only line" in capsys.readouterr().err


def test_a_failed_check_with_verbose_still_names_each_passing_check(capsys):
    _, _, err, _ = _run(capsys, ["--verbose"], **BREAKS["metadata"])

    lines = err.splitlines()
    assert len(lines) == len(CHECKS)
    assert lines[2].startswith("check_wheel: FAIL metadata: ")
    assert lines[:2] == ["check_wheel: wheel-layout ok", "check_wheel: sdist-layout ok"]


TOOL_STEPS = ("build", "venv", "install", "run-version", "run-probe")


@pytest.mark.parametrize("step", TOOL_STEPS)
def test_a_failed_tool_step_exits_3_and_stops(capsys, step):
    code, out, err, runner = _run(capsys, fail_step=step)

    assert code == 3
    assert out == ""
    assert err.splitlines() == [f"check_wheel: tool step failed: {step}: exit code 1: boom"]
    assert [call.step for call in runner.calls][-1] == step
    assert [call.step for call in runner.calls] == list(STEPS[: STEPS.index(step) + 1])


@pytest.mark.parametrize("step", TOOL_STEPS)
def test_a_tool_timeout_exits_3_and_stops(capsys, step):
    code, out, err, runner = _run(capsys, timeout_step=step)

    assert code == 3
    assert out == ""
    assert err.splitlines() == [f"check_wheel: tool step failed: {step}: timed out after the limit"]
    assert [call.step for call in runner.calls] == list(STEPS[: STEPS.index(step) + 1])


def test_every_tool_call_has_a_timeout(capsys):
    _, _, _, runner = _run(capsys)

    assert {call.step: call.timeout_s for call in runner.calls} == TIMEOUTS


def test_the_clean_runs_use_an_empty_folder_and_a_scrubbed_environment(capsys):
    _, _, _, runner = _run(capsys)

    runs = [call for call in runner.calls if call.step in ("run-version", "run-probe")]
    assert len(runs) == 3
    for call in runs:
        assert call.cwd_entries == []
        assert call.cwd is not None
        assert call.cwd.resolve() != ROOT
        assert call.env is not None
        assert set(call.env) == {"PATH", "HOME"}
        assert call.env["PATH"] == "/usr/bin:/bin"
    probe = runs[-1]
    assert probe.args[1] == "-I"
    assert "--db-path" not in probe.args
    assert probe.args[2].endswith("wheel_demo_probe.py")


def test_the_uv_steps_use_the_real_environment_and_the_checkout(capsys):
    _, _, _, runner = _run(capsys)

    uv_calls = [call for call in runner.calls if call.args[0] == "uv"]
    assert [call.step for call in uv_calls] == ["build", "venv", "install"]
    assert all(call.env is None for call in uv_calls)
    assert uv_calls[0].cwd == ROOT


def test_the_wheel_goes_into_an_environment_of_the_python_that_runs_the_check(capsys):
    _, _, _, runner = _run(capsys)

    venv_call = next(call for call in runner.calls if call.step == "venv")
    assert venv_call.args[:4] == ["uv", "venv", "--python", f"{sys.version_info.major}.{sys.version_info.minor}"]


def test_main_never_starts_a_process_with_a_fake_runner(capsys, monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("subprocess.run was called")

    monkeypatch.setattr(subprocess, "run", fail)

    code, out, err, _ = _run(capsys)

    assert (code, out, err) == (0, "", "")


def test_unknown_option_exits_2_and_runs_nothing(capsys):
    runner = FakeRunner()

    with pytest.raises(SystemExit) as exc_info:
        main(["--bogus"], runner=runner)

    assert exc_info.value.code == 2
    assert "--bogus" in capsys.readouterr().err
    assert runner.calls == []


def test_run_command_replaces_a_byte_that_is_not_utf8():
    code = "import sys; sys.stdout.buffer.write(b'a\\xffb')"

    result = run_command([sys.executable, "-c", code], None, None, 30)

    assert result.returncode == 0
    assert result.stdout == "a�b"
