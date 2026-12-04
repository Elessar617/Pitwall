"""The text helpers for workflow files can fail: each test gives them a sample that has the shape they look for."""

import pytest
from workflow_text import jobs_without_timeout, key_names, permission_blocks, run_lines, split_jobs, timeout_values

SAMPLE = """# A comment
name: Sample

on:
  push:
    tags: ["v*"]

jobs:
  first:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps:
      - uses: actions/checkout@v4
        with:
          note: ${{ github.event.head_commit.message }}
      - name: Single
        run: uv sync --dev
      - name: Block
        run: |
          echo one
          echo two

          echo three
      - name: After
        run: echo after
  second:
    runs-on: ubuntu-latest
    steps:
      - run: echo second
"""


def test_job_splitter_finds_each_job():
    jobs = split_jobs(SAMPLE)

    assert list(jobs) == ["first", "second"]
    assert "timeout-minutes: 15" in jobs["first"]
    assert "echo second" in jobs["second"]
    assert "echo second" not in jobs["first"]


def test_job_splitter_stops_at_the_next_top_level_key():
    jobs = split_jobs(SAMPLE + "\nextra:\n  key: value\n")

    assert list(jobs) == ["first", "second"]


def test_job_splitter_finds_nothing_without_a_jobs_key():
    assert split_jobs("name: x\non: push\n") == {}


def test_run_lines_finds_a_block_command():
    assert run_lines(SAMPLE) == [
        "uv sync --dev",
        "echo one",
        "echo two",
        "echo three",
        "echo after",
        "echo second",
    ]


def test_run_lines_flags_an_event_expression():
    text = "jobs:\n  a:\n    steps:\n      - run: |\n          echo ${{ github.event.head_commit.message }}\n"

    assert run_lines(text) == ["echo ${{ github.event.head_commit.message }}"]


def test_run_lines_ignores_an_expression_in_with():
    assert not any("${{" in line for line in run_lines(SAMPLE))


def test_timeout_values_read_the_line_of_a_job():
    jobs = split_jobs(SAMPLE)

    assert timeout_values(jobs["first"]) == ["15"]
    assert timeout_values(jobs["second"]) == []


def test_a_job_with_no_timeout_line_is_reported():
    assert jobs_without_timeout(SAMPLE) == ["second"]


def _job(*lines: str) -> str:
    return "jobs:\n  a:\n    runs-on: x\n" + "".join(f"    {line}\n" for line in lines)


def test_key_names_lists_each_key_outside_comments_and_blocks():
    text = _job("# note: not a key", "steps:", "  - name: One", "    run: |", "      echo a: b", "    uses: x")

    assert key_names(text) == ["jobs", "a", "runs-on", "steps", "name", "run", "uses"]


@pytest.mark.parametrize(
    ("line", "key"),
    [
        ("if: always()", "if"),
        ("continue-on-error: true", "continue-on-error"),
        ('"if": always()', '"if"'),
        ("env:", "env"),
        ("permissions: {contents: write}", "contents"),
    ],
    ids=["if", "continue-on-error", "quoted key", "env block", "flow mapping"],
)
def test_key_names_shows_a_dangerous_key(line, key):
    assert key in key_names(_job(line))


@pytest.mark.parametrize(
    ("line", "value"),
    [
        ("permissions: write-all", "write-all"),
        ("permissions: {contents: write}", "{contents: write}"),
        ('"permissions": write-all', "write-all"),
    ],
    ids=["write-all", "flow mapping", "quoted key"],
)
def test_permission_blocks_show_a_value_on_the_key_line(line, value):
    blocks = permission_blocks(_job(line))

    assert [(indent, found) for indent, found, _ in blocks] == [(4, value)]


def test_permission_blocks_list_the_lines_below_the_key():
    text = _job("permissions:", "  contents: read", "  # a comment", "  id-token: write", "timeout-minutes: 5")

    assert permission_blocks(text) == [(4, "", ["contents: read", "id-token: write"])]


def test_permission_blocks_find_a_key_outside_the_jobs():
    text = "permissions: write-all\n" + _job("permissions:", "  contents: read")

    assert [indent for indent, _, _ in permission_blocks(text)] == [0, 4]
