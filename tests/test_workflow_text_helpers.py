"""The text helpers for workflow files can fail: each test gives them a sample that has the shape they look for."""

from workflow_text import jobs_without_timeout, run_lines, split_jobs, timeout_values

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
