"""AC-38: each noqa of the login code carries its reason on the same line."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FILES = [
    "src/pitwall/openf1/client.py",
    "src/pitwall/openf1/auth.py",
    "src/pitwall/openf1/pacer.py",
    "src/pitwall/openf1/errors.py",
    "scripts/live_probe.py",
    "scripts/live_probe_checks.py",
    "scripts/derive_access_literals.py",
]
# The marker, then one or more rule codes, then a dash and a reason.
WITH_REASON = re.compile(r"noqa:\s*[A-Z]+[0-9]+(?:\s*,\s*[A-Z]+[0-9]+)*\s+-\s+\S")


@pytest.mark.parametrize("relative", FILES)
def test_every_noqa_line_has_a_dash_and_a_reason(relative):
    lines = (ROOT / relative).read_text(encoding="utf-8").splitlines()

    bare = [
        f"{relative}:{number}"
        for number, line in enumerate(lines, 1)
        if "noqa:" in line and not WITH_REASON.search(line)
    ]

    assert bare == []
