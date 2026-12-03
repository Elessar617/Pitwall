"""Each function that the release work shortened stays within 60 lines (one printed page)."""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MAX_FUNCTION_LINES = 60


def _length(path: str, name: str) -> int:
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    nodes = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]
    matches = [node for node in nodes if node.name == name]
    assert len(matches) == 1, f"expected one function named {name} in {path}"
    return (matches[0].end_lineno or matches[0].lineno) - matches[0].lineno + 1


@pytest.mark.parametrize(
    ("path", "name"),
    [
        pytest.param("src/pitwall/cli.py", "parse_args", id="parse_args"),
        pytest.param("src/pitwall/cache/db.py", "init_schema", id="init_schema"),
        pytest.param("src/pitwall/screens/live_timing.py", "_replay_worker", id="_replay_worker"),
    ],
)
def test_function_fits_one_page(path, name):
    assert _length(path, name) <= MAX_FUNCTION_LINES
