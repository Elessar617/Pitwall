"""The release checklist gives the names and the version that the package and the release workflow hold."""

import re
import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PUBLISHER_ROW = re.compile(r"^ *\| ([A-Z][^|]*?) \| `([^`]+)` \|$", re.MULTILINE)
BASH_BLOCK = re.compile(r"^ *```bash\n(.*?)^ *```$", re.DOTALL | re.MULTILINE)
FILE_NAME = re.compile(r"`((?:[\w.-]+/)*[\w.-]+\.(?:md|py|toml|yml))`")
AUDIT = "ship/docs/2026-12-23-dependency-audit.md"


def checklist() -> str:
    return (ROOT / "ship" / "release-checklist.md").read_text(encoding="utf-8")


def steps(title: str) -> list[str]:
    """Return the numbered steps of a section, each on one line."""
    section = checklist().partition(f"\n## {title}\n")[2].partition("\n## ")[0]
    return [" ".join(step.split()) for step in re.split(r"^\d+\. ", section, flags=re.MULTILINE)[1:]]


def release_workflow() -> str:
    return (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")


def project() -> dict[str, Any]:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]


def test_the_trusted_publisher_fields_are_the_names_that_the_repository_uses() -> None:
    owner, repository = project()["urls"]["Repository"].removeprefix("https://github.com/").split("/")
    environments = re.findall(r"^ +environment: (\S+)$", release_workflow(), re.MULTILINE)

    assert len(environments) == 1
    assert dict(PUBLISHER_ROW.findall(checklist())) == {
        "PyPI project name": project()["name"],
        "Owner": owner,
        "Repository name": repository,
        "Workflow name": "release.yml",
        "Environment name": environments[0],
    }


def test_the_commands_use_the_versions_of_the_package_and_of_the_workflow() -> None:
    name, version = project()["name"], project()["version"]
    (uv_version,) = set(re.findall(r'^ +version: "([^"]+)"$', release_workflow(), re.MULTILINE))
    (checkout_tag,) = set(re.findall(r"uses: actions/checkout@\S+ # (\S+)$", release_workflow(), re.MULTILINE))
    commands = [line.strip() for block in BASH_BLOCK.findall(checklist()) for line in block.splitlines()]

    assert commands == [
        "git fetch origin",
        'gh run list --workflow ci.yml --event push --commit "$(git rev-parse origin/main)" --json headSha,conclusion',
        "uv run python scripts/check_wheel.py",
        "uv audit --frozen --no-group docs --preview-features audit",
        f'git tag -a v{version} -m "v{version}" COMMIT',
        f"git push origin v{version}",
        f"uvx {name}@{version} --version",
        f"gh api repos/actions/checkout/commits/{checkout_tag} --jq .sha",
        f"gh api repos/astral-sh/uv/releases/tags/{uv_version} "
        """--jq '.assets[] | select(.name == "uv-x86_64-unknown-linux-gnu.tar.gz") | .digest'""",
        "uv run --group docs mkdocs gh-deploy",
    ]
    assert f"It must print `pitwall {version}`." in checklist()


def test_the_checks_and_the_tag_use_the_commit_that_passed_ci() -> None:
    # Without a commit, `git tag` takes the commit that is checked out, and `main` can move after CI passed.
    # The last run of `main` can belong to an older commit, so step 1 asks for the run of the newest commit.
    each = steps("Each release")
    (ci,) = [step for step in each if "gh run list" in step]
    (tag,) = [step for step in each if "git tag -a" in step]
    checks = [step for step in each if "```bash uv " in step]

    assert "The `conclusion` must be `success`." in ci
    assert "If the list or the `conclusion` is empty, CI did not end." in ci
    assert "Use the commit in `headSha` for steps 2 to 5." in ci
    assert each.index(ci) == 0
    assert each.index(tag) == 4
    assert len(checks) == 2
    assert "clean checkout of this commit" in checks[0]
    assert "write the value of `headSha` in the place of `COMMIT`" in tag


def test_each_push_to_main_starts_the_ci_run_that_step_1_reads() -> None:
    # Step 1 asks for a run with the event `push`. Without this trigger, its list stays empty. A path filter has the same
    # effect for a commit that holds only documents. So the next trigger must follow directly after the branches.
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert "\n  push:\n    branches: [main]\n  pull_request:\n" in ci


def test_the_step_of_the_publisher_says_when_pypi_deletes_it() -> None:
    (step,) = [step for step in steps("One time, before the first release") if "pending trusted publisher" in step]

    assert "PyPI deletes a pending publisher after 30 days without an upload." in step
    assert "Then add it again." in step


def test_the_named_jobs_are_the_jobs_of_the_release_workflow() -> None:
    jobs = re.findall(r"^  (\w+):$", release_workflow().partition("\njobs:\n")[2], re.MULTILINE)

    assert jobs
    assert list(dict.fromkeys(re.findall(r"[Tt]he job `(\w+)`", checklist()))) == jobs


def test_each_named_file_exists() -> None:
    named = set(FILE_NAME.findall(checklist())) - {"release.yml"}

    assert {"pyproject.toml", AUDIT} <= named
    # Old release notes and old audit records exist too, so a check for the file alone does not find an old name.
    assert {name for name in named if "/changelog/" in name} == {f"ship/changelog/v{project()['version']}.md"}
    assert {name for name in named if "dependency-audit" in name} == {AUDIT}
    assert [name for name in sorted(named) if not (ROOT / name).is_file()] == []


def test_the_version_of_the_package_has_notes_that_name_it() -> None:
    notes = ROOT / "ship" / "changelog" / f"v{project()['version']}.md"

    assert notes.is_file(), f"no release notes: {notes.name}"
    assert notes.read_text(encoding="utf-8").startswith(f"# Pitwall v{project()['version']} ")


def test_the_step_that_raises_the_version_asks_for_all_tests() -> None:
    (step,) = [line for line in checklist().splitlines() if "raise the version" in line]

    assert "Then run `uv run pytest`." in step


def test_the_roadmap_row_of_the_release_names_the_version_of_the_package() -> None:
    roadmap = (ROOT / "ROADMAP.md").read_text(encoding="utf-8")
    (row,) = [line for line in roadmap.splitlines() if line.startswith("| PyPI release |")]

    # Three numbers, and a suffix such as .post1, rc1, -rc1 or +1. So "Python 3.13" is no version of the package.
    assert set(re.findall(r"\d+\.\d+\.\d+(?:[-.+]?[a-z]*\d+)*", row)) == {project()["version"]}


def test_the_named_section_of_the_audit_exists() -> None:
    section = "Before the next build of the site"

    assert f'the section "{section}" in `{AUDIT}`' in checklist()
    assert f"## {section}" in (ROOT / AUDIT).read_text(encoding="utf-8").splitlines()
