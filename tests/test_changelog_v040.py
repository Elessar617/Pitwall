"""The changelog of v0.4.0 names each user-visible change and holds no local path, name, email, count or sha."""

import re
from pathlib import Path

import pytest

CHANGELOG = Path(__file__).resolve().parents[1] / "ship" / "changelog" / "v0.4.0.md"
TEXT = CHANGELOG.read_text(encoding="utf-8")
HEADINGS = ["## What's new", "## Upgrade notes", "## Known limitations"]
# One text for each user-visible change of the iterations 17, 18, 19 and 21, and one for each dependency floor.
CHANGES = [
    "OPENF1_USERNAME",
    "OPENF1_PASSWORD",
    "3 requests in 1 second",
    "30 requests in 60 seconds",
    "--demo",
    "--db-path",
    "pitwall-f1",
    "pitwall --version",
    "Strategy screen",
    "cache folder",
    "could not reach OpenF1",
    "uvx --from git+https://github.com/Elessar617/Pitwall pitwall",
    "16,000,000 bytes",
    "1,000,000 bytes",
    "load failed",
    "exit code",
    "cache file",
    "damaged",
    "needs a terminal",
    "square brackets",
    "control characters",
    "`textual` 8.2.7",
    "`httpx` 0.28.1",
    "`platformdirs` 4.10",
]


def test_changelog_exists_with_the_heading_and_the_sections():
    lines = TEXT.splitlines()
    positions = [lines.index(heading) for heading in HEADINGS]

    assert lines[0] == "# Pitwall v0.4.0 — Release readiness"
    assert positions == sorted(positions)


@pytest.mark.parametrize("change", CHANGES)
def test_changelog_names_each_user_visible_change(change):
    assert change in TEXT


def test_the_note_at_the_top_says_that_version_0_5_0_replaces_this_version():
    note = TEXT.split("> This release makes")[0]

    assert "Version 0.4.0 has no tag and no package on PyPI. Version 0.5.0 replaces it." in note
    assert "Since version 0.5.0, live data is free, and Pitwall has no login." in note
    link = "https://github.com/Elessar617/Pitwall/blob/main/ship/changelog/v0.5.0.md"
    assert f"Read the [notes of version 0.5.0]({link})." in note
    assert (CHANGELOG.parent / "v0.5.0.md").is_file()


def test_the_subscription_limit_says_that_live_data_is_free_now():
    limits = TEXT.split("## Known limitations")[1].splitlines()

    assert "- Live data needs an OpenF1 subscription. Since version 0.5.0, live data is free." in limits


# The forms are patterns, so that this file holds no literal path or address of its own.
FORBIDDEN_FORMS = {
    "a local path": r"/(Users|home)/",
    "an email address": r"[\w.+-]+@[\w-]+\.[a-z]",
}


@pytest.mark.parametrize("pattern", FORBIDDEN_FORMS.values(), ids=FORBIDDEN_FORMS.keys())
def test_changelog_has_no_local_path_name_or_email(pattern):
    assert re.search(pattern, TEXT) is None


def test_changelog_has_no_test_count_and_no_commit_sha():
    assert re.search(r"\b[0-9a-f]{7,40}\b", TEXT) is None
    assert "passed" not in TEXT
