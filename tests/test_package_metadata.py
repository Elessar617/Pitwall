"""The distribution is pitwall-f1 0.5.0 with two commands and complete metadata."""

import subprocess
import tomllib
from pathlib import Path

import pytest

import pitwall
from pitwall.cli import main

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
LOCK = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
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
    assert PROJECT["version"] == VERSION
    assert pitwall.__version__ == VERSION
    # `uv sync` in CI writes an old lock file again and gives no error, so only this line finds one.
    assert [package["version"] for package in LOCK["package"] if package["name"] == PROJECT["name"]] == [VERSION]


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


def test_the_build_backend_has_a_fixed_version():
    # A build does not read the lock file, so without `==` each build takes the newest release.
    assert PYPROJECT["build-system"] == {"requires": ["hatchling==1.33.0"], "build-backend": "hatchling.build"}


# Each package that hatchling needs. Their code runs in each build.
BUILD_PACKAGES = [
    "packaging==26.2",
    "pathspec==1.1.1",
    "pluggy==1.6.0",
    "tomlkit==0.15.3",
    "trove-classifiers==2026.9.21.13",
]


def test_the_packages_of_the_build_backend_have_fixed_versions():
    # The whole table is pinned, because another key, such as an index address, also changes what a build takes.
    assert PYPROJECT["tool"]["uv"] == {"build-constraint-dependencies": BUILD_PACKAGES}


def test_the_lock_file_holds_the_list_of_the_build_packages():
    assert [entry["name"] + entry["specifier"] for entry in LOCK["manifest"]["build-constraints"]] == BUILD_PACKAGES


def test_the_audit_reads_the_build_backend_and_the_list_holds_each_package_that_it_needs():
    # `uv audit` reads the lock file, and only this group puts the backend into it.
    assert PYPROJECT["dependency-groups"]["build"] == PYPROJECT["build-system"]["requires"]

    packages = {package["name"]: package for package in LOCK["package"]}
    assert PYPROJECT["dependency-groups"]["build"] == [f"hatchling=={packages['hatchling']['version']}"]
    # The list grows in the loop. The loop ends, because each name comes into the list one time.
    needed = ["hatchling"]
    for name in needed:
        needed += [entry["name"] for entry in packages[name].get("dependencies", []) if entry["name"] not in needed]

    assert sorted(f"{name}=={packages[name]['version']}" for name in needed[1:]) == BUILD_PACKAGES


def test_the_build_settings_name_only_the_package_and_the_files_of_the_source_archive():
    # A new key, such as `force-include`, can put another file into an archive.
    targets = PYPROJECT["tool"]["hatch"]["build"]["targets"]

    assert PYPROJECT["tool"]["hatch"] == {"build": {"targets": targets}}
    assert targets == {"wheel": {"packages": ["src/pitwall"]}, "sdist": {"include": targets["sdist"]["include"]}}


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
