"""The help text, the README and the site name pitwall --demo, and no document names the old recording folder."""

from pathlib import Path

import pytest

from pitwall.cli import parse_args

ROOT = Path(__file__).resolve().parents[1]
DOCUMENTS = ["README.md", "www/getting-started.md", "www/features/live.md", "www/dev-log.md"]
HELP_EXAMPLES = [
    "  pitwall",
    "  pitwall --demo",
    "  pitwall --demo --replay-speed 10",
    "  pitwall --replay DIR",
    "  pitwall --live",
]


def test_help_examples_are_exactly_the_five_lines(capsys):
    with pytest.raises(SystemExit):
        parse_args(["--help"])
    lines = capsys.readouterr().out.splitlines()
    start = lines.index("examples:") + 1
    end = lines.index("", start)

    assert lines[start:end] == HELP_EXAMPLES


@pytest.mark.parametrize("name", DOCUMENTS)
def test_the_readme_and_the_site_use_pitwall_demo(name):
    text = (ROOT / name).read_text(encoding="utf-8")

    assert "pitwall --demo" in text
    assert "tests/fixtures" not in text
