"""Read the text of a workflow file without a YAML parser: jobs, run commands and timeout lines.

The lockfile holds no YAML parser, so the tests read lines. Each function works on text with the layout of
the workflow files of this repo: a job key at two spaces under `jobs:`, and a key at its own indent.
"""

import re

JOB_KEY = re.compile(r"^  ([A-Za-z0-9_-]+):\s*$")
RUN_KEY = re.compile(r"^(\s*)(?:- )?run:\s*(.*)$")
TIMEOUT_KEY = re.compile(r"^\s*timeout-minutes:\s*(\S+)\s*$")
BLOCK_MARKS = ("|", ">", "|-", ">-", "|+", ">+")


def split_jobs(text: str) -> dict[str, str]:
    """Return the text of each job below `jobs:`, by job name. A key at the left edge ends the jobs."""
    jobs: dict[str, list[str]] = {}
    current: list[str] | None = None
    in_jobs = False
    for line in text.splitlines():
        if not in_jobs:
            in_jobs = line.rstrip() == "jobs:"
            continue
        if line and not line.startswith(" "):
            break
        match = JOB_KEY.match(line)
        if match:
            current = jobs.setdefault(match.group(1), [])
        elif current is not None:
            current.append(line)
    return {name: "\n".join(lines) for name, lines in jobs.items()}


def _key_indent(match: re.Match[str], line: str) -> int:
    """Return the column of the `run` key, which is two columns right of a dash when the key follows `- `."""
    return len(match.group(1)) + (2 if line.lstrip().startswith("- ") else 0)


def run_lines(text: str) -> list[str]:
    """Return each command line of each `run:` key, in order. A block scalar gives one entry for each line."""
    lines = text.splitlines()
    found: list[str] = []
    index = 0
    while index < len(lines):
        match = RUN_KEY.match(lines[index])
        index += 1
        if not match:
            continue
        if match.group(2) not in BLOCK_MARKS:
            found.append(match.group(2).strip())
            continue
        indent = _key_indent(match, lines[index - 1])
        # The block ends at the first non-blank line that is not indented deeper than its key.
        while index < len(lines) and (
            not lines[index].strip() or len(lines[index]) - len(lines[index].lstrip()) > indent
        ):
            if lines[index].strip():
                found.append(lines[index].strip())
            index += 1
    return found


def timeout_values(job_text: str) -> list[str]:
    """Return the value of each `timeout-minutes:` line of a job."""
    return [match.group(1) for line in job_text.splitlines() if (match := TIMEOUT_KEY.match(line))]


def jobs_without_timeout(text: str) -> list[str]:
    """Return the name of each job that has no `timeout-minutes:` line."""
    return [name for name, job in split_jobs(text).items() if not timeout_values(job)]
