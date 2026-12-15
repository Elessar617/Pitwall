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
    "getattr-on-importlib-with-a-chain-of-three-texts": (
        "import importlib; getattr(importlib, 'imp' + 'ort_' + 'module')('record_feed')"
    ),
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
    "chain-of-three-texts-of-no-import": "'a' + 'b' + 'c'",
}


@pytest.mark.parametrize("source", FAULT_SOURCES.values(), ids=FAULT_SOURCES.keys())
def test_the_import_scan_finds_each_fault(source):
    assert len(import_faults(source)) == 1


@pytest.mark.parametrize("source", PLAIN_SOURCES.values(), ids=PLAIN_SOURCES.keys())
def test_the_import_scan_finds_no_fault_in_a_plain_import(source):
    assert import_faults(source) == []


# Roots of the modules that start a thread or a process. A job program must start none outside `pitwall.jobloop`:
# a thread that a lookup blocks must never hold the exit of the program.
THREAD_ROOTS = {"threading", "_thread", "concurrent", "multiprocessing"}
# The one module of the job code that may import a thread root.
THREAD_HOME = "pitwall/jobloop.py"
SRC = Path(__file__).resolve().parents[1] / "src"


def _pitwall_names(path: Path) -> list[str]:
    """The dotted name of each `pitwall` module that the file imports, and the names `from pitwall.x import y` may load.

    A relative import raises ValueError: the scan cannot follow it, and it must not pass with no word.
    """
    names: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names if alias.name.split(".")[0] == "pitwall")
        if isinstance(node, ast.ImportFrom):
            if node.level > 0:
                raise ValueError(f"{path}: relative import that the scan cannot follow")  # noqa: TRY003 - names the file
            if node.module is not None and node.module.split(".")[0] == "pitwall":
                names.append(node.module)
                names.extend(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def _files_of(name: str, src: Path) -> list[Path]:
    """The files that `import name` runs: the module or the package file, and the `__init__.py` of each parent package."""
    parts = name.split(".")
    found = [src.joinpath(*parts[:depth], "__init__.py") for depth in range(1, len(parts))]
    found.append(src.joinpath(*parts[:-1], f"{parts[-1]}.py"))
    found.append(src.joinpath(*parts, "__init__.py"))
    return [path for path in found if path.is_file()]


def thread_closure(script: Path, src: Path, limit: int | None = None) -> set[Path]:
    """The files of `src` that the script loads, found by its import statements. No module is imported.

    Bound: each file enters the list once, so the loop ends within the number of files in `src` plus one passes.
    A `limit` that is too small raises AssertionError, because a closure that stopped early would pass with no word.
    """
    bound = limit if limit is not None else len(list(src.rglob("*.py"))) + 1
    queued: set[Path] = set()
    todo = [script]
    for _ in range(bound):
        if not todo:
            break
        path = todo.pop()
        for name in _pitwall_names(path):
            for found in _files_of(name, src):
                if found not in queued:
                    queued.add(found)
                    todo.append(found)
    if todo:
        raise AssertionError(f"the thread scan needs more than {bound} passes")  # noqa: TRY003 - names the bound
    return queued


def thread_importers(script: Path, src: Path, limit: int | None = None) -> list[str]:
    """The files that the script loads, outside THREAD_HOME, and that import a thread root. The script counts too."""
    files = [script, *thread_closure(script, src, limit)]
    named = ((path, path.relative_to(src).as_posix() if path != script else script.name) for path in files)
    return sorted(name for path, name in named if name != THREAD_HOME and imported_roots(path) & THREAD_ROOTS)


def small_tree(tmp_path: Path, job: str, files: dict[str, str]) -> tuple[Path, Path]:
    """A job program and a `src` folder that holds the given files and an empty `pitwall` package."""
    src = tmp_path / "src"
    for name, text in {"pitwall/__init__.py": "", **files}.items():
        path = src / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    script = tmp_path / "job.py"
    script.write_text(job, encoding="utf-8")
    return script, src


@pytest.mark.parametrize("script", ["schedule_feed_recorder.py", "record_feed.py"])
def test_no_job_program_loads_a_thread_import_outside_the_job_loop(script):
    closure = {path.relative_to(SRC).as_posix() for path in thread_closure(SCRIPTS / script, SRC)}

    assert THREAD_HOME in closure
    assert thread_importers(SCRIPTS / script, SRC) == []


THREAD_IMPORTS = {
    "threading": "import threading",
    "private-thread-module": "import _thread",
    "concurrent-futures": "import concurrent.futures",
    "from-concurrent-futures": "from concurrent.futures import ThreadPoolExecutor",
    "multiprocessing": "import multiprocessing",
}


@pytest.mark.parametrize("line", THREAD_IMPORTS.values(), ids=THREAD_IMPORTS.keys())
def test_the_thread_scan_finds_a_thread_import_two_modules_away(tmp_path, line):
    files = {"pitwall/first.py": "import pitwall.second\n", "pitwall/second.py": f"{line}\n"}
    script, src = small_tree(tmp_path, "import pitwall.first\n", files)

    assert thread_importers(script, src) == ["pitwall/second.py"]


# One way to load a file for each id: the line of `pitwall/first.py`, the other files and the file with the thread import.
IMPORT_FORMS = {
    "from-package-name": ("from pitwall import second", {"pitwall/second.py": "import threading"}, "pitwall/second.py"),
    "from-module": ("from pitwall.second import thing", {"pitwall/second.py": "import threading"}, "pitwall/second.py"),
    "import-module": ("import pitwall.second", {"pitwall/second.py": "import threading"}, "pitwall/second.py"),
    "package-init-file": (
        "import pitwall.pkg",
        {"pitwall/pkg/__init__.py": "import threading"},
        "pitwall/pkg/__init__.py",
    ),
    "parent-package-init-file": (
        "import pitwall.pkg.leaf",
        {"pitwall/pkg/__init__.py": "import threading", "pitwall/pkg/leaf.py": "leaf = 1"},
        "pitwall/pkg/__init__.py",
    ),
}


@pytest.mark.parametrize(("line", "files", "found"), IMPORT_FORMS.values(), ids=IMPORT_FORMS.keys())
def test_the_thread_scan_follows_each_form_of_a_pitwall_import(tmp_path, line, files, found):
    script, src = small_tree(tmp_path, "import pitwall.first\n", {"pitwall/first.py": f"{line}\n", **files})

    assert thread_importers(script, src) == [found]


def test_the_thread_scan_lets_the_job_loop_and_no_other_module_import_a_thread_root(tmp_path):
    files = {"pitwall/jobloop.py": "import threading\n", "pitwall/other.py": "import threading\n"}
    script, src = small_tree(tmp_path, "import pitwall.jobloop\nimport pitwall.other\n", files)

    assert thread_importers(script, src) == ["pitwall/other.py"]


def test_the_thread_scan_finds_a_thread_import_in_the_job_program_itself(tmp_path):
    script, src = small_tree(tmp_path, "import threading\nimport pitwall.first\n", {"pitwall/first.py": "first = 1\n"})

    assert thread_importers(script, src) == ["job.py"]


def test_the_thread_scan_ignores_a_module_that_no_job_program_loads(tmp_path):
    files = {"pitwall/first.py": "first = 1\n", "pitwall/unused.py": "import threading\n"}
    script, src = small_tree(tmp_path, "import pitwall.first\n", files)

    assert thread_importers(script, src) == []


def test_the_thread_scan_ends_on_two_modules_that_import_each_other(tmp_path):
    files = {"pitwall/first.py": "import pitwall.second\n", "pitwall/second.py": "import pitwall.first\n"}
    script, src = small_tree(tmp_path, "import pitwall.first\n", files)

    assert thread_importers(script, src) == []


def test_the_thread_scan_refuses_a_relative_import_that_it_cannot_follow(tmp_path):
    files = {"pitwall/first.py": "from . import second\n", "pitwall/second.py": "import threading\n"}
    script, src = small_tree(tmp_path, "import pitwall.first\n", files)

    with pytest.raises(ValueError, match="relative import"):
        thread_importers(script, src)


def test_the_thread_scan_fails_loud_when_its_bound_is_too_small(tmp_path):
    files = {"pitwall/first.py": "import pitwall.second\n", "pitwall/second.py": "import threading\n"}
    script, src = small_tree(tmp_path, "import pitwall.first\n", files)

    with pytest.raises(AssertionError, match="more than 1 passes"):
        thread_importers(script, src, limit=1)
