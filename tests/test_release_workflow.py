"""The release workflow is a text contract: trigger, permissions, order of the steps and pinned actions."""

import re
from pathlib import Path

import pytest
from workflow_text import jobs_without_timeout, run_lines, split_jobs, timeout_values

FOLDER = Path(__file__).resolve().parents[1] / ".github" / "workflows"
RELEASE = (FOLDER / "release.yml").read_text(encoding="utf-8")
CI = (FOLDER / "ci.yml").read_text(encoding="utf-8")
JOBS = split_jobs(RELEASE)
TAG_CHECK = 'uv run python scripts/check_release_tag.py "$GITHUB_REF_NAME"'
PUBLISH = "uv publish --trusted-publishing always"
SHARED_COMMANDS = ["uv run ruff check .", "uv run ruff format --check .", "uv run ty check"]
PINNED_USES = re.compile(r"^\s*(?:- )?uses: [\w./-]+@[0-9a-f]{40} # v\d+$")


def _line_of(lines: list[str], command: str) -> int:
    assert command in lines, f"{command!r} is not a run command"
    return lines.index(command)


def _pytest_line(text: str) -> str:
    return next(line for line in run_lines(text) if line.startswith("uv run pytest"))


def test_release_has_the_two_jobs():
    assert list(JOBS) == ["gates", "publish"]


def test_release_runs_only_on_a_v_tag():
    trigger = RELEASE.split("\njobs:", 1)[0].split("\non:", 1)[1]

    assert "push:" in trigger
    assert 'tags: ["v*"]' in trigger
    for forbidden in ("branches:", "pull_request", "workflow_dispatch", "schedule"):
        assert forbidden not in trigger


def test_only_the_publish_job_has_id_token_write():
    assert RELEASE.count("id-token: write") == 1
    assert "id-token: write" in JOBS["publish"]
    assert "contents: read" in JOBS["gates"]
    assert "id-token" not in JOBS["gates"]


def test_only_the_publish_job_uses_the_pypi_environment():
    assert RELEASE.count("environment: pypi") == 1
    assert "environment: pypi" in JOBS["publish"]


def test_publish_needs_the_gates_job():
    assert re.search(r"^    needs: gates$", JOBS["publish"], re.MULTILINE)


def test_publish_builds_then_publishes_with_trusted_publishing():
    publish, gates = run_lines(JOBS["publish"]), run_lines(JOBS["gates"])

    assert _line_of(publish, "uv build") < _line_of(publish, PUBLISH)
    assert not any(line.startswith(("uv build", "uv publish")) for line in gates)


def test_both_jobs_check_out_the_commit_of_the_tag():
    assert not re.search(r"^\s*(?:- )?ref:", RELEASE, re.MULTILINE)


def test_gates_run_the_tag_check_first_among_the_gates():
    lines = run_lines(JOBS["gates"])

    assert _line_of(lines, "uv sync --dev") < _line_of(lines, TAG_CHECK) < lines.index(_pytest_line(JOBS["gates"]))


def test_gates_hold_the_same_test_line_as_ci():
    assert _pytest_line(JOBS["gates"]) == _pytest_line(CI)
    ci_lines, gate_lines = run_lines(CI), run_lines(JOBS["gates"])
    for command in SHARED_COMMANDS:
        assert command in ci_lines
        assert command in gate_lines


def test_gates_run_the_wheel_check():
    lines = run_lines(JOBS["gates"])

    assert _line_of(lines, "uv run python scripts/check_wheel.py --verbose") > _line_of(lines, "uv run ty check")


def test_no_token_and_no_secret():
    for text in ("secrets.", "password", "PYPI_TOKEN"):
        assert text not in RELEASE
    assert not re.search(r"^\s*token:", RELEASE, re.MULTILINE)


def test_no_expression_inside_a_run_command():
    assert not any("${{" in line for line in run_lines(RELEASE))


def test_every_action_is_pinned_to_a_full_sha():
    uses = [line for line in RELEASE.splitlines() if "uses:" in line]

    assert len(uses) == 4
    assert all(PINNED_USES.match(line) for line in uses)


def test_the_first_comment_states_the_rules():
    comment = []
    for line in RELEASE.splitlines():
        if not line.startswith("#"):
            break
        comment.append(line)
    text = " ".join(part.removeprefix("#").strip() for part in comment)

    assert "no field of the event" in text
    assert "only the Pitwall application" in text
    assert "github.event" not in text


@pytest.mark.parametrize(("job", "minutes"), [("gates", "15"), ("publish", "10")])
def test_each_job_has_a_timeout(job, minutes):
    values = timeout_values(JOBS[job])

    assert jobs_without_timeout(RELEASE) == []
    assert values == [minutes]
    assert values[0].isdigit()
    assert 1 <= int(values[0]) <= 30
