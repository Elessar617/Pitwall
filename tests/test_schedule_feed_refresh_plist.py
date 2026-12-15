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
DYNAMIC_IMPORTS = {
    "__import__",
    "import_module",
    "run_path",
    "run_module",
    "exec_module",
    "load_module",
    "exec",
    "eval",
    "resolve_name",
    "locate",
    "safeimport",
    "find_spec",
}
# Rules d and f read each text of this set: `getattr(builtins, "__import__")` names the import by its text.
DYNAMIC_TEXTS = {"__import__", "import_module"}


def _import_faults_of(node: ast.Import | ast.ImportFrom, where: str) -> list[str]:
    """Rules a and c, and the imports of rule e: `from sys import path` and `import sys as <alias>`."""
    if isinstance(node, ast.Import):
        return [f"{where}: alias of sys" for alias in node.names if alias.name == "sys" and alias.asname]
    if node.level > 0:  # rule a
        return [f"{where}: relative import of {node.module or '.'}"]
    faults = [
        f"{where}: alias of {alias.name}" for alias in node.names if alias.name in DYNAMIC_IMPORTS and alias.asname
    ]
    if node.module == "sys":
        faults += [f"{where}: import of sys.path" for alias in node.names if alias.name == "path"]
    return faults


def _name_faults_of(node: ast.Name | ast.Attribute, where: str) -> list[str]:
    """Rule b: a name or an attribute of DYNAMIC_IMPORTS. Rule e: the attribute `sys.path`."""
    name = node.id if isinstance(node, ast.Name) else node.attr
    if name in DYNAMIC_IMPORTS:
        return [f"{where}: use of {name}"]
    is_sys_path = (
        name == "path"
        and isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "sys"
    )
    return [f"{where}: use of sys.path"] if is_sys_path else []


def _joined_text(node: ast.AST) -> str | None:
    """The text of a constant, or of a chain of `+` over texts, or None for any other node.

    Bound: the recursion goes as deep as the chain of `+` in the source, and Python limits that depth.
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _joined_text(node.left), _joined_text(node.right)
        return None if left is None or right is None else left + right
    return None


def _text_faults_of(node: ast.AST, where: str) -> list[str]:
    """Rule d: a text constant of DYNAMIC_TEXTS. Rule f: a `+` of texts whose result is in DYNAMIC_TEXTS."""
    if isinstance(node, ast.Constant) and node.value in DYNAMIC_TEXTS:
        return [f"{where}: the text {node.value}"]
    if isinstance(node, ast.BinOp) and _joined_text(node) in DYNAMIC_TEXTS:
        return [f"{where}: the joined text {_joined_text(node)}"]
    return []


def _faults_of(node: ast.AST) -> list[str]:
    """The faults of one node, by the six rules of `import_faults`."""
    where = f"line {getattr(node, 'lineno', 0)}"
    if isinstance(node, ast.Import | ast.ImportFrom):
        return _import_faults_of(node, where)
    if isinstance(node, ast.Name | ast.Attribute):
        return _name_faults_of(node, where)
    return _text_faults_of(node, where)


def import_faults(source: str) -> list[str]:
    """One text for each fault of the source, by six rules: (a) a relative import, (b) a name or an attribute of
    DYNAMIC_IMPORTS, (c) an import of one of those names with an `as` alias, (d) a text constant of DYNAMIC_TEXTS,
    (e) the attribute `sys.path`, `from sys import path` and `import sys as <alias>`, and (f) a `+` of texts whose
    result is in DYNAMIC_TEXTS.

    A job program runs under `python -I`, so a relative import fails at run time. A dynamic import hides a module name
    from the scan of `imported_roots`. The name `importlib` alone is no fault. The scan is a proxy: a form that nobody
    listed passes it (`ctypes`, a text that `''.join` or an f-string builds). The sure guard is a run under `-I`, which
    fails loud for a sibling import.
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
    "from-sys-import-path": "from sys import path; path.append('/x')",
    "sys-with-alias": "import sys as s; s.path.insert(0, '/x')",
    "pkgutil-resolve-name": "import pkgutil; pkgutil.resolve_name('record_feed')",
    "pydoc-locate": "import pydoc; pydoc.locate('record_feed')",
    "pydoc-safeimport": "import pydoc; pydoc.safeimport('record_feed')",
    "importlib-util-find-spec": "import importlib.util; importlib.util.find_spec('record_feed')",
    "getattr-on-importlib-with-joined-texts": "import importlib; getattr(importlib, 'import_' + 'module')('record_feed')",
    "eval-of-a-text": "eval('1')",
}
PLAIN_SOURCES = {
    "plain-import": "import json",
    "plain-from": "from pitwall import models",
    "importlib-name-only": "import importlib",
    "sys-use-without-path": "import sys; sys.exit(1)",
    "from-import-with-alias": "from pathlib import Path as P",
    "os-path-join": "import os; os.path.join('a', 'b')",
    "a-variable-named-path": "path = 'a'; path.upper()",
    "sys-argv": "import sys; sys.argv",
    "joined-texts-of-no-import": "'a' + 'b'",
    "from-sys-import-argv": "from sys import argv; argv",
}


@pytest.mark.parametrize("source", FAULT_SOURCES.values(), ids=FAULT_SOURCES.keys())
def test_the_import_scan_finds_each_fault(source):
    assert len(import_faults(source)) == 1


@pytest.mark.parametrize("source", PLAIN_SOURCES.values(), ids=PLAIN_SOURCES.keys())
def test_the_import_scan_finds_no_fault_in_a_plain_import(source):
    assert import_faults(source) == []
