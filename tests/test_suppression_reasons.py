"""Each noqa in src, scripts and tests carries its rule codes and its reason in the same comment."""

import io
import re
import tokenize
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
# Pairs of (folder below the repo root, glob pattern). The test checks each Python file that a pair names.
FOLDERS = (("src", "**/*.py"), ("scripts", "*.py"), ("tests", "*.py"))
# The login code. pytest skips a test with an empty list, so one test pins that the list holds these files.
LOGIN_FILES = [
    "src/pitwall/openf1/client.py",
    "src/pitwall/openf1/auth.py",
    "src/pitwall/openf1/pacer.py",
    "src/pitwall/openf1/errors.py",
    "scripts/live_probe.py",
    "scripts/live_probe_checks.py",
    "scripts/derive_access_literals.py",
]
FILES = [
    path.relative_to(ROOT).as_posix() for folder, pattern in FOLDERS for path in sorted((ROOT / folder).glob(pattern))
]
# A comment that holds the directive, in the line form or in the file form.
DIRECTIVE = re.compile(r"#\s*(?:ruff:\s*)?noqa\b")
# The marker, then one or more rule codes, then a dash and a reason.
WITH_REASON = re.compile(r"noqa:\s*[A-Z]+[0-9]+(?:\s*,\s*[A-Z]+[0-9]+)*\s+-\s+\S")
# The samples build the marker from two parts, so a search for the marker by line does not match this file.
LINE_MARK = "# " + "noqa"
FILE_MARK = "# ruff: " + "noqa"
SAMPLES = {
    "codes and a reason": (f"x = 1  {LINE_MARK}: E501 - the URL is one token\n", []),
    "two codes and a reason": (f"x = 1  {LINE_MARK}: E501, S603 - a long fixed command\n", []),
    "file form with a reason": (f"{FILE_MARK}: S101 - each check here is an assert\n", []),
    "the marker in a string": (f'text = "{LINE_MARK}"\n', []),
    "no code": (f"x = 1  {LINE_MARK}\n", [1]),
    "no reason": (f"x = 1  {LINE_MARK}: E501\n", [1]),
    "no dash": (f"x = 1  {LINE_MARK}: E501 the URL is one token\n", [1]),
    "file form with no code": (f"x = 1\n{FILE_MARK}\n", [2]),
}


def bare_noqa_lines(source: str) -> list[int]:
    """Return the line number of each comment that holds the directive with no rule code or no reason."""
    tokens = tokenize.generate_tokens(io.StringIO(source).readline)
    return [
        token.start[0]
        for token in tokens
        if token.type == tokenize.COMMENT and DIRECTIVE.search(token.string) and not WITH_REASON.search(token.string)
    ]


@pytest.mark.parametrize(("source", "bare"), SAMPLES.values(), ids=SAMPLES.keys())
def test_the_checker_reports_a_noqa_with_no_code_or_no_reason(source, bare):
    assert bare_noqa_lines(source) == bare


@pytest.mark.parametrize(("folder", "pattern"), FOLDERS)
def test_each_folder_of_the_list_holds_a_python_file(folder, pattern):
    assert any((ROOT / folder).glob(pattern))


def test_the_checked_files_hold_the_login_code():
    assert set(LOGIN_FILES) <= set(FILES)


@pytest.mark.parametrize("relative", FILES)
def test_every_noqa_line_has_a_dash_and_a_reason(relative):
    source = (ROOT / relative).read_text(encoding="utf-8")

    bare = [f"{relative}:{number}" for number in bare_noqa_lines(source)]

    assert bare == []
