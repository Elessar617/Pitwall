"""Each new script of the release work is on the include list of the type checker."""

import tomllib
from pathlib import Path

import pytest

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


@pytest.mark.parametrize(
    "script",
    [
        "wheel_demo_probe.py",
        "check_wheel.py",
        "check_release_tag.py",
        "derive_circuit_lines.py",
        "make_session_switch_fixture.py",
        "derive_session_switch_literals.py",
        "record_feed.py",
        "schedule_feed_recorder.py",
        "schedule_feed_refresh.py",
    ],
)
def test_ty_include_names_the_script(script):
    include = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"]["ty"]["src"]["include"]

    assert f"scripts/{script}" in include
