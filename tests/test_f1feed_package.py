"""The f1feed package: no Textual, no rich and no screens import, and a fixed set of public names."""

import ast
import subprocess
import sys
import types
from pathlib import Path

import pitwall.f1feed as package

PACKAGE_DIR = Path(package.__file__).parent
PUBLIC_NAMES = {
    "FeedClient",
    "FeedPolicy",
    "FeedEvent",
    "FeedState",
    "DEFAULT_TOPICS",
    "FeedError",
    "FeedRefusedError",
    "FeedProtocolError",
    "FeedTooLargeError",
    "FeedDroppedError",
}
# The only modules that the package may import besides the standard library and its own modules.
ALLOWED_THIRD_PARTY = {"httpx", "pitwall"}


def test_importing_f1feed_does_not_load_textual_or_screens():
    # When click is installed, httpx loads its own command line, and that loads rich. The docs tools install click.
    code = (
        "import sys\n"
        "sys.modules['click'] = None\n"
        "import pitwall.f1feed\n"
        "bad =[name for name in sys.modules if name.split('.')[0] in {'textual', 'rich'} or name.startswith('pitwall.screens')]\n"
        "print(','.join(sorted(bad)))\n"
    )

    result = subprocess.run(  # noqa: S603 - the command is a fixed list built in this test
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=False, timeout=60
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ""


def imported_modules(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


def test_the_package_imports_only_the_standard_library_httpx_and_pitwall_modules_that_hold_no_ui():
    for path in sorted(PACKAGE_DIR.glob("*.py")):
        for name in imported_modules(path):
            top = name.split(".")[0]
            assert top in sys.stdlib_module_names | ALLOWED_THIRD_PARTY, (path.name, name)
            assert not name.startswith("pitwall.screens"), (path.name, name)
            if top == "pitwall":
                assert name in {"pitwall", "pitwall.http_cap", "pitwall.textsafe"} or name.startswith(
                    "pitwall.f1feed"
                ), (
                    path.name,
                    name,
                )


def test_public_names_are_the_documented_set():
    exported = set(package.__all__)
    public_attributes = {
        name
        for name, value in vars(package).items()
        if not name.startswith("_") and not isinstance(value, types.ModuleType)
    }

    assert exported == PUBLIC_NAMES
    assert public_attributes == PUBLIC_NAMES
    assert all(hasattr(package, name) for name in PUBLIC_NAMES)
