"""The property list of the refresh job, its label against the scheduler patterns, and the imports of the job programs."""

import ast
import fnmatch
import plistlib
import sys
from pathlib import Path

import pytest
import schedule_feed_recorder as sched
import schedule_feed_refresh as refresh
from schedule_feed_fakes import (  # noqa: F401 - pytest finds the fixture by name
    UID,
    World,
    at,
    make_race,
    no_real_world,
)

pytestmark = pytest.mark.usefixtures("no_real_world")

REFRESH_LABEL = refresh.REFRESH_LABEL
SELFTEST_LABEL = refresh.SELFTEST_LABEL
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
KEYS = [
    "Label",
    "ProgramArguments",
    "StartCalendarInterval",
    "RunAtLoad",
    "WorkingDirectory",
    "StandardOutPath",
    "StandardErrorPath",
    "KeepAlive",
]


def host_of(repo: str) -> sched.Host:
    return sched.Host(repo=Path(repo), agents_dir=Path("/agents"), uid=UID)


def test_the_refresh_property_list_has_exactly_these_keys_and_values():
    plist = refresh.build_plist(host_of("/r"))

    assert list(plist) == KEYS
    assert plist == {
        "Label": "dev.pitwall.feed-refresh",
        "ProgramArguments": [
            sched.CAFFEINATE,
            "-is",
            "/r/.venv/bin/python",
            "-I",
            "/r/scripts/schedule_feed_recorder.py",
            "install",
            "--days",
            "7",
        ],
        "StartCalendarInterval": [
            {"Hour": 0, "Minute": 0},
            {"Hour": 3, "Minute": 0},
            {"Hour": 6, "Minute": 0},
            {"Hour": 9, "Minute": 0},
            {"Hour": 12, "Minute": 0},
            {"Hour": 15, "Minute": 0},
            {"Hour": 18, "Minute": 0},
            {"Hour": 21, "Minute": 0},
        ],
        "RunAtLoad": True,
        "WorkingDirectory": "/r",
        "StandardOutPath": "/dev/null",
        "StandardErrorPath": "/r/data/live-validation/feed/logs/dev.pitwall.feed-refresh.err.log",
        "KeepAlive": False,
    }
    assert "LaunchOnlyOnce" not in plist
    assert plistlib.loads(plistlib.dumps(plist)) == plist


def test_the_refresh_program_runs_the_scheduler_install_with_seven_days(monkeypatch):
    program = refresh.build_plist(host_of("/r"))["ProgramArguments"]

    args = sched.parse_args(program[5:])
    monkeypatch.setattr(sched, "DEFAULT_DAYS", 9)
    later = refresh.build_plist(host_of("/r"))["ProgramArguments"]

    assert (program[0], program[3]) == (sched.CAFFEINATE, "-I")
    assert (args.command, args.days, args.dry_run) == ("install", 7, False)
    assert later[-2:] == ["--days", "7"]


@pytest.mark.parametrize("label", [REFRESH_LABEL, SELFTEST_LABEL], ids=["refresh", "selftest"])
def test_each_refresh_label_is_outside_each_pattern_of_the_scheduler(label):
    assert not sched.is_job_label(label)
    assert not fnmatch.fnmatchcase(f"{label}.plist", f"{sched.LABEL_PREFIX}.*.plist")


def test_the_scheduler_commands_leave_the_refresh_job_alone(tmp_path, capsys):
    world = World(tmp_path, [make_race(start=at(6, 13))])
    assert world.refresh("install") == 0
    assert world.main("install") == 0
    capsys.readouterr()
    refresh_file = world.agents / f"{REFRESH_LABEL}.plist"
    recorder_file = world.agents / f"{sched.LABEL_PREFIX}.2026-23-race.plist"

    listed, truncated = sched.installed_labels(world.host())
    status_code = world.main("status")
    shown_by_status = capsys.readouterr().out
    uninstall_code = world.main("uninstall")

    assert (listed, truncated) == ([recorder_file.stem], False)
    assert (status_code, uninstall_code) == (0, 0)
    assert REFRESH_LABEL not in shown_by_status
    assert not recorder_file.exists()
    assert refresh_file.exists()
    assert world.launchctl.states == {REFRESH_LABEL: "idle"}


def imported_roots(path: Path) -> set[str]:
    """The root name of each module that the file imports."""
    roots: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        if isinstance(node, ast.ImportFrom) and node.module is not None:
            roots.add(node.module.split(".")[0])
    return roots


# Names that run or load code that the scan of imports cannot see. Rule b reads each name and attribute of this set.
DYNAMIC_IMPORTS = {"__import__", "import_module", "run_path", "run_module", "exec_module", "load_module", "exec"}
# Rule d reads each text constant of this set: `getattr(builtins, "__import__")` names the import by its text.
DYNAMIC_TEXTS = {"__import__", "import_module"}


def _faults_of(node: ast.AST) -> list[str]:
    """The faults of one node, by the five rules of `import_faults`."""
    where = f"line {getattr(node, 'lineno', 0)}"
    if isinstance(node, ast.ImportFrom):
        if node.level > 0:  # rule a
            return [f"{where}: relative import of {node.module or '.'}"]
        return [
            f"{where}: alias of {alias.name}" for alias in node.names if alias.name in DYNAMIC_IMPORTS and alias.asname
        ]  # rule c
    if isinstance(node, ast.Name | ast.Attribute):
        name = node.id if isinstance(node, ast.Name) else node.attr
        if name in DYNAMIC_IMPORTS:  # rule b
            return [f"{where}: use of {name}"]
        if (
            name == "path"
            and isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "sys"
        ):
            return [f"{where}: use of sys.path"]  # rule e
    if isinstance(node, ast.Constant) and node.value in DYNAMIC_TEXTS:  # rule d
        return [f"{where}: the text {node.value}"]
    return []


def import_faults(source: str) -> list[str]:
    """One text for each fault of the source, by five rules: (a) a relative import, (b) a name or an attribute of
    DYNAMIC_IMPORTS, (c) an import of one of those names with an `as` alias, (d) a text constant of DYNAMIC_TEXTS and
    (e) the attribute `sys.path`.

    A job program runs under `python -I`, so a relative import fails at run time. A dynamic import hides a module name
    from the scan of `imported_roots`. The name `importlib` alone is no fault. The scan is a proxy: a form that nobody
    listed passes it. The sure guard is a run under `-I`, which fails loud for a sibling import.
    """
    return [fault for node in ast.walk(ast.parse(source)) for fault in _faults_of(node)]


@pytest.mark.parametrize("script", ["schedule_feed_recorder.py", "record_feed.py"])
def test_no_script_that_a_job_runs_imports_a_sibling_script(script):
    source = (SCRIPTS / script).read_text(encoding="utf-8")
    roots = imported_roots(SCRIPTS / script)

    assert "pitwall" in roots
    assert roots <= set(sys.stdlib_module_names) | {"httpx", "pitwall"}
    assert import_faults(source) == []


FAULT_SOURCES = {
    "relative-from-dot": "from . import schedule_feed_refresh",
    "relative-from-module": "from .schedule_feed_refresh import main",
    "dunder-import": "__import__('record_feed')",
    "import-module-call": "import importlib; importlib.import_module('record_feed')",
    "bare-import-module-call": "from importlib import import_module; import_module('record_feed')",
    "aliased-import-module": "from importlib import import_module as load; load('record_feed')",
    "getattr-on-builtins": "import builtins; getattr(builtins, '__import__')('record_feed')",
    "name-bound-to-dunder-import": "f = __import__; f('record_feed')",
    "importlib-util-exec-module": (
        "import importlib.util; spec = importlib.util.spec_from_file_location('m', 'record_feed.py'); "
        "module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)"
    ),
    "runpy-run-path": "import runpy; runpy.run_path('record_feed.py')",
    "runpy-run-module": "import runpy; runpy.run_module('record_feed')",
    "source-file-loader-load-module": (
        "from importlib.machinery import SourceFileLoader; SourceFileLoader('m', 'record_feed.py').load_module()"
    ),
    "exec-of-a-file": "exec(open('record_feed.py').read())",
    "sys-path-append": "import sys; sys.path.append('/x')",
}
PLAIN_SOURCES = {
    "plain-import": "import json",
    "plain-from": "from pitwall import models",
    "importlib-name-only": "import importlib",
    "sys-use-without-path": "import sys; sys.exit(1)",
    "from-import-with-alias": "from pathlib import Path as P",
}


@pytest.mark.parametrize("source", FAULT_SOURCES.values(), ids=FAULT_SOURCES.keys())
def test_the_import_scan_finds_each_fault(source):
    assert len(import_faults(source)) == 1


@pytest.mark.parametrize("source", PLAIN_SOURCES.values(), ids=PLAIN_SOURCES.keys())
def test_the_import_scan_finds_no_fault_in_a_plain_import(source):
    assert import_faults(source) == []
