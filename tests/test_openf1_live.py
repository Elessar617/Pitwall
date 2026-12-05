"""Source-text checks of the live timing module and the track map module."""

import ast
import re
from pathlib import Path


def test_ac11_live_timing_imports_hoisted():
    """AC-11a: LiveTimingScreen function-local track_map imports hoisted."""

    pattern = re.compile(r"^\s+(import|from)\s")
    repo_root = Path(__file__).resolve().parent.parent
    file_path = repo_root / "src" / "pitwall" / "screens" / "live_timing.py"
    matches = []
    with open(file_path, encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            if pattern.match(line):
                matches.append((line_no, line.strip()))

    assert not matches, f"Found indented imports in live_timing.py: {matches}"


def test_ac11_track_map_no_any():
    """AC-11b: track_map.py has zero Any usages."""

    repo_root = Path(__file__).resolve().parent.parent
    file_path = repo_root / "src" / "pitwall" / "screens" / "track_map.py"
    with open(file_path, encoding="utf-8") as f:
        content = f.read()

    matches = re.findall(r"\bAny\b", content)
    assert len(matches) == 0, f"Found {len(matches)} occurrences of 'Any' in track_map.py"


def test_ac11_init_map_signature():
    """AC-11b: _init_map's signature is fully typed with no bare list or Any."""

    repo_root = Path(__file__).resolve().parent.parent
    file_path = repo_root / "src" / "pitwall" / "screens" / "live_timing.py"
    with open(file_path, encoding="utf-8") as f:
        tree = ast.parse(f.read())

    class InitMapFinder(ast.NodeVisitor):
        def __init__(self):
            self.node = None

        def visit_FunctionDef(self, node):
            if node.name == "_init_map":
                self.node = node
            self.generic_visit(node)

    finder = InitMapFinder()
    finder.visit(tree)

    assert finder.node is not None, "Could not find _init_map function in live_timing.py"

    args = finder.node.args
    assert len(args.args) >= 2, "Expected self and location_points arguments"
    loc_points_arg = args.args[1]
    assert loc_points_arg.arg == "location_points"

    annotation = loc_points_arg.annotation
    assert annotation is not None, "location_points has no type annotation"

    annotation_src = ast.unparse(annotation)
    assert annotation_src != "list", "location_points should not be a bare list"
    assert "Any" not in annotation_src, "location_points signature should not contain Any"

    returns = finder.node.returns
    assert returns is not None, "_init_map has no return type annotation"
    returns_src = ast.unparse(returns)
    assert "Any" not in returns_src, "_init_map return type should not contain Any"
