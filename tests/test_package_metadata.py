"""The distribution is pitwall-f1 0.5.0 with two commands and complete metadata."""

import subprocess
import tomllib
from pathlib import Path

import pytest

import pitwall
from pitwall.cli import main

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
PROJECT = PYPROJECT["project"]
VERSION = "0.5.0"
CLASSIFIERS = [
    "Development Status :: 4 - Beta",
    "Environment :: Console",
    "Intended Audience :: End Users/Desktop",
    "Programming Language :: Python :: 3 :: Only",
    "Programming Language :: Python :: 3.13",
    "Programming Language :: Python :: 3.14",
    "Programming Language :: Python :: 3.15",
    "Topic :: Games/Entertainment",
    "Topic :: Terminals",
]
URLS = {
    "Homepage": "https://elessar617.github.io/Pitwall/",
    "Repository": "https://github.com/Elessar617/Pitwall",
    "Issues": "https://github.com/Elessar617/Pitwall/issues",
    "Changelog": "https://github.com/Elessar617/Pitwall/tree/main/ship/changelog",
}
KEYWORDS = ["f1", "formula1", "tui", "textual", "live-timing"]


def test_distribution_name_is_pitwall_f1():
    assert PROJECT["name"] == "pitwall-f1"


def test_two_commands_run_the_same_function():
    assert PROJECT["scripts"] == {"pitwall": "pitwall.cli:main", "pitwall-f1": "pitwall.cli:main"}


def test_the_version_is_the_same_in_the_three_places():
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))

    assert PROJECT["version"] == VERSION
    assert pitwall.__version__ == VERSION
    # `uv sync` in CI writes an old lock file again and gives no error, so only this line finds one.
    assert [package["version"] for package in lock["package"] if package["name"] == PROJECT["name"]] == [VERSION]


def test_the_version_command_prints_the_version(capsys):
    with pytest.raises(SystemExit) as exc_info:
        main(["--version"])

    assert exc_info.value.code == 0
    assert capsys.readouterr().out == f"pitwall {VERSION}\n"


def test_metadata_has_readme_license_keywords_classifiers_and_urls():
    assert PROJECT["readme"] == "README.md"
    # MIT covers the code. The second license covers the OpenF1 data that the package holds.
    assert PROJECT["license"] == "MIT AND CC-BY-NC-SA-4.0"
    assert PROJECT["license-files"] == ["LICENSE", "LICENSE-DATA.md"]
    assert PROJECT["keywords"] == KEYWORDS
    assert PROJECT["classifiers"] == CLASSIFIERS
    assert PROJECT["urls"] == URLS


def test_authors_hold_the_name_and_no_email():
    assert PROJECT["authors"] == [{"name": "Pitwall contributors"}]


def test_platformdirs_is_a_dependency():
    assert "platformdirs>=4.10" in PROJECT["dependencies"]


def test_no_license_classifier():
    assert [name for name in PROJECT["classifiers"] if name.startswith("License ::")] == []


def test_sdist_include_list_holds_no_scaffold_path():
    sdist = PYPROJECT["tool"]["hatch"]["build"]["targets"]["sdist"]

    assert sdist["include"] == ["/src/pitwall", "/README.md", "/LICENSE", "/LICENSE-DATA.md", "/pyproject.toml"]


def test_no_tracked_file_outside_the_package_folder_matches_the_sdist_include_list():
    include = PYPROJECT["tool"]["hatch"]["build"]["targets"]["sdist"]["include"]
    listing = subprocess.run(
        ["git", "ls-files", "src"],  # noqa: S607 - git comes from the PATH of the developer
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    outside = [name for name in listing.stdout.splitlines() if not name.startswith("src/pitwall/")]

    matched = [
        name
        for name in outside
        for entry in include
        if Path(name) == Path(entry.lstrip("/")) or Path(entry.lstrip("/")) in Path(name).parents
    ]

    assert "src/README.md" in outside
    assert matched == []
