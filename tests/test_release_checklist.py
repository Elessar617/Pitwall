"""The release checklist gives the names and the version that the package and the release workflow hold."""

import re
import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PUBLISHER_ROW = re.compile(r"^ *\| ([A-Z][^|]*?) \| `([^`]+)` \|$", re.MULTILINE)
BASH_BLOCK = re.compile(r"^ *```bash\n(.*?)^ *```$", re.DOTALL | re.MULTILINE)
FILE_NAME = re.compile(r"`((?:[\w.-]+/)*[\w.-]+\.(?:md|py|toml|yml))`")
AUDIT = "ship/docs/2026-12-24-dependency-audit.md"
BACKEND_TEST = "tests/test_package_metadata.py"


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
        "uv lock",
        "uv export --frozen --only-group build --no-hashes --no-annotate --no-header",
        "uv lock",
        "uv audit --frozen --no-group docs --preview-features audit",
        "uv run python scripts/check_wheel.py",
        "uv lock --upgrade-package 'NAME==VERSION'",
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


def test_the_step_of_the_release_run_says_what_the_job_build_checks() -> None:
    (step,) = [step for step in steps("Each release") if step.startswith("Open the run of `release.yml`")]

    assert "The job `build` makes the two archives, and it checks their names and their metadata." in step
    assert "scripts/check_wheel.py --dist dist" in release_workflow().partition("\n  build:\n")[2]


def test_the_steps_for_the_build_backend_name_each_place_that_holds_a_version() -> None:
    files = {name: (ROOT / name).read_text(encoding="utf-8") for name in ("pyproject.toml", BACKEND_TEST)}
    (requirement,) = tomllib.loads(files["pyproject.toml"])["build-system"]["requires"]
    backend = requirement.partition("==")[0]
    each = steps("If you change the version of the build backend")
    (version,) = [step for step in each if f"`{backend}==`" in step]
    (packages,) = [step for step in each if "`build-constraint-dependencies`" in step]

    assert (
        f"Open <https://pypi.org/project/{backend}/#history>, and select a release that is at least 7 days old."
        in each[0]
    )
    assert "the two places with" in version
    assert {name: files[name].count(requirement) for name in files} == {"pyproject.toml": 2, BACKEND_TEST: 1}
    assert "build-constraint-dependencies = [" in files["pyproject.toml"]
    assert "`BUILD_PACKAGES`" in packages
    assert f"equal to the printed lines, without the line of `{backend}`." in packages
    assert "\nBUILD_PACKAGES = [" in files[BACKEND_TEST]
    assert [name for step in (version, packages) for name in files if f"`{name}`" in step] == [*files, *files]
    assert each[-1].startswith("Run the dependency audit and the package check. Each must end with exit code 0.")


def test_the_section_of_the_build_backend_says_what_the_two_uv_steps_leave_open() -> None:
    # Only uv reads the list, and only from the project file of its folder. `uv lock` alone never raises a package that
    # still fits.
    section = checklist().partition("\n## If you change the version of the build backend\n")[2].partition("\n## ")[0]

    assert (
        "A build does not read `uv.lock`. When uv runs in a checkout, it takes the versions of the backend "
        "and of its packages from `pyproject.toml`. In another folder, an install of the source archive uses "
        "the version of `hatchling`, and the newest releases of the other packages."
    ) in section
    assert "To change only one of these packages, skip steps 1 and 2." in section
    assert "In step 3, use this command in the place of `uv lock`." in section
    assert "Write the package and its new version in the place of `NAME` and `VERSION`." in section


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


def roadmap_row() -> str:
    roadmap = (ROOT / "ROADMAP.md").read_text(encoding="utf-8")
    (row,) = [line for line in roadmap.splitlines() if line.startswith("| PyPI release |")]
    return row


def test_the_roadmap_row_of_the_release_names_the_version_of_the_package() -> None:
    # Three numbers, and a suffix such as .post1, rc1, -rc1 or +1. So "Python 3.13" is no version of the package.
    assert set(re.findall(r"\d+\.\d+\.\d+(?:[-.+]?[a-z]*\d+)*", roadmap_row())) == {project()["version"]}


def test_the_roadmap_row_of_the_release_says_if_it_will_happen() -> None:
    # The roadmap promises this for each item. The owner decided on 2026-12-24 to finish on GitHub only.
    assert roadmap_row().startswith("| PyPI release | Not planned now. ")
    # The tag starts the workflow that uploads the package.
    assert f"Do not push the tag `v{project()['version']}` before the first steps of this list" in roadmap_row()
    # A release changes this answer. Then this test is wrong, so the step for the row names this file.
    assert f"`tests/{Path(__file__).name}`" in steps("After the first release")[1]


def test_the_checklist_tells_how_to_publish_the_site_without_a_release() -> None:
    section = checklist().partition("\n## After the first release\n")[2]
    third, fourth = steps("After the first release")[2:4]

    assert "To publish the site without a release, do only steps 3 and 4." in section
    assert "Before the next build of the site" in third
    assert fourth.startswith("Publish the site from `main` to the branch `gh-pages`.")


def test_the_named_section_of_the_audit_exists() -> None:
    section = "Before the next build of the site"

    assert f'the section "{section}" in `{AUDIT}`' in checklist()
    assert f"## {section}" in (ROOT / AUDIT).read_text(encoding="utf-8").splitlines()
