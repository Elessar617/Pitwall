"""Code shape: no function in the checked folders is over 60 lines, and no Python file is over 800 lines.

The folder lists below are the only place that names the checked files.
A later change adds more folders to these constants.
"""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# Pairs of (folder below the repo root, glob pattern) for the function length test.
FUNCTION_FOLDERS = (("src", "**/*.py"), ("scripts", "*.py"), ("tests", "*.py"))
# Pairs of (folder below the repo root, glob pattern) for the file length test.
FILE_FOLDERS = (("src", "**/*.py"), ("scripts", "*.py"), ("tests", "*.py"))
MAX_FUNCTION_LINES = 60
MAX_FILE_LINES = 800


def _python_files(folders: tuple[tuple[str, str], ...]) -> list[Path]:
    found: list[Path] = []
    for folder, pattern in folders:
        found.extend(sorted((ROOT / folder).glob(pattern)))
    return found


def _function_lengths(path: Path) -> list[tuple[int, str, int]]:
    """Return (line number, name, length in lines) of each function in the file."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        (node.lineno, node.name, (node.end_lineno or node.lineno) - node.lineno + 1)
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    ]


# A glob that matches nothing would make the two length tests pass with no file checked.
@pytest.mark.parametrize(("folder", "pattern"), sorted({*FUNCTION_FOLDERS, *FILE_FOLDERS}))
def test_each_folder_of_the_lists_holds_a_python_file(folder, pattern):
    assert any((ROOT / folder).glob(pattern))


def test_no_function_is_over_60_lines():
    too_long = [
        f"{path.relative_to(ROOT)}:{number} {name} {length}"
        for path in _python_files(FUNCTION_FOLDERS)
        for number, name, length in _function_lengths(path)
        if length > MAX_FUNCTION_LINES
    ]

    assert too_long == [], "functions over 60 lines: " + ", ".join(too_long)


def test_no_python_file_is_over_800_lines():
    too_long = [
        f"{path.relative_to(ROOT)} {length}"
        for path in _python_files(FILE_FOLDERS)
        if (length := len(path.read_text(encoding="utf-8").splitlines())) > MAX_FILE_LINES
    ]

    assert too_long == [], "files over 800 lines: " + ", ".join(too_long)
