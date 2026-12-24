"""The release workflow is a text contract: trigger, permissions, order of the steps and pinned actions."""

import hashlib
import re
from pathlib import Path

import pytest
from workflow_text import (
    jobs_without_timeout,
    key_names,
    lines_out_of_form,
    permission_blocks,
    run_lines,
    split_jobs,
    timeout_values,
)

FOLDER = Path(__file__).resolve().parents[1] / ".github" / "workflows"
RELEASE = (FOLDER / "release.yml").read_text(encoding="utf-8")
CI = (FOLDER / "ci.yml").read_text(encoding="utf-8")
JOBS = split_jobs(RELEASE)
TAG_CHECK = 'uv run python scripts/check_release_tag.py "$GITHUB_REF_NAME"'
PUBLISH = "uv publish --trusted-publishing always"
# The script needs only the standard library, so the job that makes the archives installs no package for the check.
ARCHIVE_CHECK = "uv run --no-project python scripts/check_wheel.py --dist dist --verbose"
SHARED_COMMANDS = ["uv run ruff check .", "uv run ruff format --check .", "uv run ty check"]
PINNED_USES = re.compile(r"^\s*(?:- )?uses: [\w./-]+@[0-9a-f]{40} # v\d+$")


# Each action that the workflow may use, at the commit that its tag named on 2026-12-03 (read with gh api).
CHECKOUT = ("actions/checkout", "11d5960a326750d5838078e36cf38b85af677262")
SETUP_UV = ("astral-sh/setup-uv", "d4b2f3b6ecc6e67c4457f6d3e41ec42d3d0fcb86")
UPLOAD = ("actions/upload-artifact", "ea165f8d65b6e75b540449e92b4886f43607fa02")
DOWNLOAD = ("actions/download-artifact", "d3f86a106a0bac45b974a628896c90dbdf5c8093")
GATE_COMMANDS = [
    'git merge-base --is-ancestor "$GITHUB_SHA" refs/remotes/origin/main',
    "uv sync --dev",
    'uv run python scripts/check_release_tag.py "$GITHUB_REF_NAME"',
    "uv run pytest -W error --cov=pitwall --cov-report=term",
    "uv run ruff check .",
    "uv run ruff format --check .",
    "uv run ty check",
    "uv run python scripts/check_wheel.py --verbose",
]


def _line_of(lines: list[str], command: str) -> int:
    assert command in lines, f"{command!r} is not a run command"
    return lines.index(command)


def _pytest_line(text: str) -> str:
    return next(line for line in run_lines(text) if line.startswith("uv run pytest"))


def test_release_has_the_three_jobs():
    assert list(JOBS) == ["gates", "build", "publish"]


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
    assert "id-token" not in JOBS["build"]


def test_only_the_publish_job_uses_the_pypi_environment():
    assert RELEASE.count("environment: pypi") == 1
    assert "environment: pypi" in JOBS["publish"]


def test_build_needs_gates_and_publish_needs_build():
    assert re.search(r"^    needs: gates$", JOBS["build"], re.MULTILINE)
    assert re.search(r"^    needs: build$", JOBS["publish"], re.MULTILINE)
    assert "needs:" not in JOBS["gates"]


def test_the_build_job_builds_and_the_publish_job_only_uploads():
    assert run_lines(JOBS["build"]) == ["uv build", ARCHIVE_CHECK]
    assert run_lines(JOBS["publish"]) == [PUBLISH]
    assert not any(line.startswith(("uv build", "uv publish")) for line in run_lines(JOBS["gates"]))


def test_the_archives_of_the_upload_are_checked_before_they_move():
    # The job gates builds other archives. Only this step reads the files that go to PyPI, and its failure stops the job.
    build = JOBS["build"]

    assert build.index("run: uv build\n") < build.index(f"run: {ARCHIVE_CHECK}\n") < build.index(f"uses: {UPLOAD[0]}@")


def test_the_publish_job_has_no_checkout():
    assert "actions/checkout" not in JOBS["publish"]
    assert "actions/checkout" in JOBS["build"]


def test_the_archives_move_as_one_artifact():
    upload, download = JOBS["build"], JOBS["publish"]

    assert "actions/upload-artifact@" in upload
    assert "actions/download-artifact@" in download
    for text in (upload, download):
        assert re.search(r"^\s+name: dist$", text, re.MULTILINE)
        assert re.search(r"^\s+path: dist/$", text, re.MULTILINE)
    assert re.search(r"^\s+if-no-files-found: error$", upload, re.MULTILINE)


def test_each_checkout_takes_the_commit_of_the_tag():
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

    assert len(uses) == 7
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
    assert "only job publish holds the identity and runs no code of the project" in text


@pytest.mark.parametrize(("job", "minutes"), [("gates", "15"), ("build", "10"), ("publish", "10")])
def test_each_job_has_a_timeout(job, minutes):
    values = timeout_values(JOBS[job])

    assert jobs_without_timeout(RELEASE) == []
    assert values == [minutes]
    assert values[0].isdigit()
    assert 1 <= int(values[0]) <= 30


def _steps_using(text: str, action: str) -> list[str]:
    """Return the text of each step that uses the action. A step starts at a dash at six spaces."""
    steps = re.split(r"^      - ", text, flags=re.MULTILINE)[1:]
    return [step for step in steps if f"uses: {action}@" in step]


# The SHA-256 of uv-x86_64-unknown-linux-gnu.tar.gz of uv 0.11.12. The pinned action knows no checksum of this version.
UV_SHA256 = "9acdecddacba550ee616c02bb4616d894352022550c5977524556fd5077ce1d4"
UV_INPUTS = ["with:", 'version: "0.11.12"', f'checksum: "{UV_SHA256}"', "enable-cache: false"]


def test_each_uv_install_pins_the_version_and_the_checksum_and_uses_no_cache():
    installs = [step for job in JOBS.values() for step in _steps_using(job, "astral-sh/setup-uv")]

    assert len(installs) == 3
    for step in installs:
        lines = [line.strip() for line in step.splitlines() if line.strip()]
        assert lines[lines.index("with:") :] == UV_INPUTS


# The full ref name: git reads a short name as a tag first, so a tag called origin/main would win.
ON_MAIN = 'git merge-base --is-ancestor "$GITHUB_SHA" refs/remotes/origin/main'


def test_each_checkout_keeps_no_credentials():
    checkouts = [step for job in JOBS.values() for step in _steps_using(job, "actions/checkout")]

    assert len(checkouts) == 2
    for step in checkouts:
        assert re.search(r"^\s+persist-credentials: false$", step, re.MULTILINE)
    gates_checkout = _steps_using(JOBS["gates"], "actions/checkout")[0]
    assert re.search(r"^\s+fetch-depth: 0$", gates_checkout, re.MULTILINE)


def test_gates_check_that_the_commit_is_on_main():
    gates = JOBS["gates"]

    assert run_lines(gates)[0] == ON_MAIN
    assert "name: Commit is on main" in gates
    assert gates.index("uses: actions/checkout@") < gates.index(f"run: {ON_MAIN}") < gates.index("name: Install uv")


PERMITTED_KEYS = {
    "name",
    "on",
    "push",
    "tags",
    "jobs",
    "gates",
    "build",
    "publish",
    "runs-on",
    "timeout-minutes",
    "permissions",
    "contents",
    "id-token",
    "steps",
    "uses",
    "run",
    "needs",
    "environment",
    "with",
    "version",
    "checksum",
    "enable-cache",
    "fetch-depth",
    "persist-credentials",
    "path",
    "if-no-files-found",
}
EXPECTED_PERMISSIONS = {"gates": ["contents: read"], "build": ["contents: read"], "publish": ["id-token: write"]}


def test_the_workflow_uses_only_the_listed_keys():
    assert sorted(set(key_names(RELEASE)) - PERMITTED_KEYS) == []


@pytest.mark.parametrize("job", sorted(EXPECTED_PERMISSIONS))
def test_each_job_has_exactly_these_permissions(job):
    blocks = permission_blocks(JOBS[job])

    assert blocks == [(4, "", EXPECTED_PERMISSIONS[job])]


def test_no_permissions_key_stands_outside_the_jobs():
    assert len(permission_blocks(RELEASE)) == len(EXPECTED_PERMISSIONS)


def test_each_line_of_the_workflow_has_the_plain_form():
    assert lines_out_of_form(RELEASE) == []


def test_each_job_uses_exactly_these_actions():
    found = {job: re.findall(r"uses: (\S+)@(\S+)", text) for job, text in JOBS.items()}

    assert found == {
        "gates": [CHECKOUT, SETUP_UV],
        "build": [CHECKOUT, SETUP_UV, UPLOAD],
        "publish": [SETUP_UV, DOWNLOAD],
    }


def test_the_gates_job_runs_exactly_these_commands():
    assert run_lines(JOBS["gates"]) == GATE_COMMANDS


def test_each_job_runs_on_a_hosted_runner():
    runners = [re.findall(r"^    runs-on: (.+)$", text, re.MULTILINE) for text in JOBS.values()]

    assert runners == [["ubuntu-latest"]] * 3


# The SHA-256 of the bytes of release.yml at its last review. Each change of the file needs a new review.
REVIEWED_SHA256 = "6756d2aeb220a52decebbf9bd4d3245ec3fd657728897489723d90c4bb3064ef"


def test_the_text_of_the_workflow_is_the_reviewed_text():
    found = hashlib.sha256((FOLDER / "release.yml").read_bytes()).hexdigest()

    assert found == REVIEWED_SHA256, (
        f"release.yml changed. Get a review of the change, then set REVIEWED_SHA256 to {found}."
    )
