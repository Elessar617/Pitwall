"""The public surface of pitwall.feedsource (SPEC 23, criterion 21)."""

import ast
import subprocess
import sys
import types
from pathlib import Path

import pitwall.feedsource as package

SOURCE = Path(package.__file__).parent
PUBLIC = {"FeedSource", "FeedOptions", "RestartPolicy", "SessionChoice", "choose_session"}
BANNED_ROOTS = ("textual", "rich")
BANNED_PREFIX = "pitwall.screens"


def test_importing_feedsource_does_not_load_textual_or_screens():
    # When click is installed, httpx loads its own command line, and that loads rich. The docs tools install click.
    code = (
        "import sys\n"
        "sys.modules['click'] = None\n"
        "import pitwall.feedsource\n"
        "banned = sorted(m for m in sys.modules if m.split('.')[0] in ('textual', 'rich') "
        "or m == 'pitwall.screens' or m.startswith('pitwall.screens.'))\n"
        "print(banned)\n"
    )

    done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True, timeout=60)  # noqa: S603 - the interpreter and the fixed code are ours

    assert done.stdout.strip() == "[]"
    assert done.stderr == ""


def _imported_modules(path: Path) -> list[str]:
    names = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            names.append(node.module)
    return names


def test_no_source_file_of_the_package_imports_textual_rich_or_screens():
    files = sorted(SOURCE.glob("*.py"))

    assert len(files) >= 5
    for path in files:
        for name in _imported_modules(path):
            assert name.split(".")[0] not in BANNED_ROOTS, (path.name, name)
            assert not name.startswith(BANNED_PREFIX), (path.name, name)


def test_public_names_are_the_documented_set():
    exported = {
        name
        for name, value in vars(package).items()
        if not name.startswith("_") and not isinstance(value, types.ModuleType)
    }

    assert set(package.__all__) == PUBLIC
    assert len(package.__all__) == len(PUBLIC)
    assert exported == PUBLIC
