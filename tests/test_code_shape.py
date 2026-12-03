"""Code shape: each noqa gives a reason and no function in scripts/ is over 60 lines.

The folder lists below are the only place that names the checked files.
A later change adds more folders to these two constants.
"""

import ast
import io
import re
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Pairs of (folder below the repo root, glob pattern) for the noqa test.
NOQA_FOLDERS = (("src", "**/*.py"), ("scripts", "*.py"))
# Pairs of (folder below the repo root, glob pattern) for the function length test.
FUNCTION_FOLDERS = (("scripts", "*.py"),)
MAX_FUNCTION_LINES = 60
# A noqa directive: the marker, then rule codes, then " - " and a reason.
DIRECTIVE = re.compile(r"(?:^|#)\s*(?:ruff:\s*)?noqa\b")
WITH_REASON = re.compile(r"noqa:\s*[A-Z]+[0-9]+(?:\s*,\s*[A-Z]+[0-9]+)*\s+-\s+\S")


def _python_files(folders: tuple[tuple[str, str], ...]) -> list[Path]:
    found: list[Path] = []
    for folder, pattern in folders:
        found.extend(sorted((ROOT / folder).glob(pattern)))
    return found


def _noqa_comments(path: Path) -> list[tuple[int, str]]:
    """Return (line number, comment text) of each comment that holds a noqa directive."""
    source = path.read_text(encoding="utf-8")
    tokens = tokenize.generate_tokens(io.StringIO(source).readline)
    return [
        (token.start[0], token.string)
        for token in tokens
        if token.type == tokenize.COMMENT and DIRECTIVE.search(token.string)
    ]


def _function_lengths(path: Path) -> list[tuple[int, str, int]]:
    """Return (line number, name, length in lines) of each function in the file."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        (node.lineno, node.name, (node.end_lineno or node.lineno) - node.lineno + 1)
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    ]


def test_each_noqa_in_src_and_scripts_gives_a_reason():
    bare = [
        f"{path.relative_to(ROOT)}:{number}"
        for path in _python_files(NOQA_FOLDERS)
        for number, comment in _noqa_comments(path)
        if not WITH_REASON.search(comment)
    ]

    assert bare == [], "noqa without codes and a reason: " + ", ".join(bare)


def test_no_function_in_scripts_is_over_60_lines():
    too_long = [
        f"{path.relative_to(ROOT)}:{number} {name} {length}"
        for path in _python_files(FUNCTION_FOLDERS)
        for number, name, length in _function_lengths(path)
        if length > MAX_FUNCTION_LINES
    ]

    assert too_long == [], "functions over 60 lines: " + ", ".join(too_long)
