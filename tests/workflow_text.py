"""Read the text of a workflow file without a YAML parser: jobs, run commands and timeout lines.

The lockfile holds no YAML parser, so the tests read lines. Each function works on text with the layout of
the workflow files of this repo: a job key at two spaces under `jobs:`, and a key at its own indent.
"""

import re

JOB_KEY = re.compile(r"^  ([A-Za-z0-9_-]+)\s*:\s*$")
RUN_KEY = re.compile(r"^(\s*)(?:- )?run\s*:\s*(.*)$")
TIMEOUT_KEY = re.compile(r"^\s*timeout-minutes\s*:\s*(\S+)\s*$")
BLOCK_MARKS = ("|", ">", "|-", ">-", "|+", ">+")


def split_jobs(text: str) -> dict[str, str]:
    """Return the text of each job below `jobs:`, by job name. A key at the left edge ends the jobs."""
    jobs: dict[str, list[str]] = {}
    current: list[str] | None = None
    in_jobs = False
    for line in text.splitlines():
        if not in_jobs:
            in_jobs = re.fullmatch(r"jobs\s*:\s*", line) is not None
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


KEY_LINE = re.compile(r"^(\s*)(?:- )?(\S+?)\s*:(?:\s+(.*))?$")
PERMISSIONS_KEY = re.compile(r"""^(\s*)["']?permissions["']?\s*:\s*(.*)$""")
FLOW_KEY = re.compile(r"([^\s{},:]+):")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def key_names(text: str) -> list[str]:
    """Return each mapping key outside comments and outside block scalars, in order.

    A quoted key keeps its quotes, and a key inside a flow mapping (`{a: b}`) counts as a key, so that
    a test shows each form that a plain reader would miss.
    """
    lines = text.splitlines()
    keys: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        match = KEY_LINE.match(line)
        if line.lstrip().startswith("#") or not match:
            continue
        value = match.group(3) or ""
        keys.append(match.group(2))
        if value.startswith("{"):
            keys.extend(FLOW_KEY.findall(value))
        if value in BLOCK_MARKS:
            key_column = _key_indent(match, line)
            while index < len(lines) and (not lines[index].strip() or _indent(lines[index]) > key_column):
                index += 1
    return keys


def permission_blocks(text: str) -> list[tuple[int, str, list[str]]]:
    """Return (indent, value on the key line, lines below the key) for each `permissions` key of the text."""
    lines = text.splitlines()
    blocks = []
    for number, line in enumerate(lines):
        match = PERMISSIONS_KEY.match(line)
        if not match:
            continue
        indent, below = len(match.group(1)), []
        for later in lines[number + 1 :]:
            if later.strip() and _indent(later) <= indent:
                break
            if later.strip() and not later.lstrip().startswith("#"):
                below.append(later.strip())
        blocks.append((indent, match.group(2).strip(), below))
    return blocks


# The one plain form of a line of a workflow file: a key line has an even indent, an optional dash, a lower case key and the
# colon right after the key. A value is a plain text that starts with a letter or a digit, a double quoted text with no
# escape, or the exact list ["v*"]. Each other YAML form is out of form, so that no parser has to know it.
PLAIN_KEY_LINE = re.compile(r'(?:  )*(?:- )?[a-z][a-z-]*:(?: ([A-Za-z0-9].*|"[^"\\]*"|\["v\*"\]))?')


def lines_out_of_form(text: str) -> list[str]:
    """Return each line that is not an empty line, a comment line or a key line of the plain form."""
    out = []
    for line in text.split("\n"):
        if not line or (
            line.isprintable()
            and line == line.rstrip()
            and (line.lstrip(" ").startswith("#") or PLAIN_KEY_LINE.fullmatch(line))
        ):
            continue
        out.append(line)
    return out
