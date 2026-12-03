"""The docstrings of the OpenF1 login code fit the line width and state their limits."""

import inspect
import tomllib
from pathlib import Path

from pitwall.openf1.pacer import RequestPacer

ROOT = Path(__file__).resolve().parent.parent


def test_every_line_of_auth_fits_the_line_width_of_ruff():
    width = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["ruff"]["line-length"]
    lines = (ROOT / "src/pitwall/openf1/auth.py").read_text(encoding="utf-8").splitlines()

    too_long = [(number, len(line)) for number, line in enumerate(lines, start=1) if len(line) > width]

    assert too_long == []


def test_the_pacer_docstring_states_that_one_pacer_serves_one_event_loop():
    doc = inspect.getdoc(RequestPacer) or ""

    assert "One pacer serves one event loop." in doc
