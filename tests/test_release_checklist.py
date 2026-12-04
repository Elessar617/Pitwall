"""The release checklist gives the names and the version that the package and the release workflow hold."""

import re
import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PUBLISHER_ROW = re.compile(r"^ *\| ([A-Z][^|]*?) \| `([^`]+)` \|$", re.MULTILINE)
BASH_BLOCK = re.compile(r"^ *```bash\n(.*?)^ *```$", re.DOTALL | re.MULTILINE)
FILE_NAME = re.compile(r"`((?:[\w.-]+/)*[\w.-]+\.(?:md|py|toml|yml))`")
AUDIT = "ship/docs/2026-12-03-dependency-audit.md"


def checklist() -> str:
    return (ROOT / "ship" / "release-checklist.md").read_text(encoding="utf-8")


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
        "uv run python scripts/check_wheel.py",
        "uv audit --frozen --no-group docs --preview-features audit",
        f'git tag -a v{version} -m "v{version}"',
        f"git push origin v{version}",
        f"uvx {name}@{version} --version",
        f"gh api repos/actions/checkout/commits/{checkout_tag} --jq .sha",
        f"gh api repos/astral-sh/uv/releases/tags/{uv_version} "
        """--jq '.assets[] | select(.name == "uv-x86_64-unknown-linux-gnu.tar.gz") | .digest'""",
        "uv run --group docs mkdocs gh-deploy",
    ]
    assert f"It must print `pitwall {version}`." in checklist()


def test_the_named_jobs_are_the_jobs_of_the_release_workflow() -> None:
    jobs = re.findall(r"^  (\w+):$", release_workflow().partition("\njobs:\n")[2], re.MULTILINE)

    assert jobs
    assert list(dict.fromkeys(re.findall(r"[Tt]he job `(\w+)`", checklist()))) == jobs


def test_each_named_file_exists() -> None:
    named = set(FILE_NAME.findall(checklist())) - {"release.yml"}

    assert {"pyproject.toml", AUDIT, f"ship/changelog/v{project()['version']}.md"} <= named
    assert [name for name in sorted(named) if not (ROOT / name).is_file()] == []


def test_the_named_section_of_the_audit_exists() -> None:
    section = "Before the next build of the site"

    assert f'the section "{section}" in `{AUDIT}`' in checklist()
    assert f"## {section}" in (ROOT / AUDIT).read_text(encoding="utf-8").splitlines()
