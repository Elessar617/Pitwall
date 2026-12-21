"""The draft changelog of the next release names each user-visible change and holds no local path, email, count or sha."""

import re
from pathlib import Path

import pytest
import schedule_feed_recorder
import schedule_feed_refresh

CHANGELOG = Path(__file__).resolve().parents[1] / "ship" / "changelog" / "unreleased.md"
TEXT = CHANGELOG.read_text(encoding="utf-8")
HEADINGS = ["## What's new", "## Upgrade notes", "## Known limitations"]
CHANGES = [
    "lone surrogates",
    "free F1 live-timing feed",
    "next session and its start time",
    "stale",
    "estimated track map",
    "Track · positions estimated",
    "No estimated map. Pitwall has no data for this circuit.",
    "clears the tower and the map",
    "session name",
    "first pit stop",
    "OPENF1_USERNAME",
    "OPENF1_PASSWORD",
    "Keychain",
    "no login",
    "dev.pitwall.openf1",
    "security delete-generic-password",
    "21 columns at most",
    "--:--:--",
    "comes from the feed heartbeat",
    "the status line shows no name",
    "one hour after its planned end",
    "does not repeat a pit event",
    "its own warning toast",
    "no error trace",
    "shows as no gap",
    "150 seconds at most",
    "with fresh or stale data, and with each tower view",
    "the map clock stays wrong",
    "far in the future",
    "first full update of the new session",
    "the wait ends at the first timing update after 60 seconds of feed time",
    "zero-width joiner",
    "first 1,024 characters",
    "folds tabs and line breaks to one space",
    "jumps by more than 8",
    "starts at the heartbeat time",
    "a very deep JSON value in the season data now shows `load failed`",
    "`--replay` with a folder that you cannot reach now gives the usage error `replay directory does not exist`",
    "CI runs the full test suite on Python 3.13, 3.14 and 3.15",
    "scripts/record_feed.py",
    "0 with at least one record, 1 with none, 2 for a bad command line, and 3 when the run or the job removal fails",
    "more than 10 minutes from the local clock",
    "scripts/schedule_feed_recorder.py",
    schedule_feed_recorder.EXIT_CODES_TEXT,
    "scripts/schedule_feed_refresh.py",
    "every 3 hours and at each login",
    schedule_feed_refresh.EXIT_CODES_TEXT,
    "ends at its time limit of 600 seconds",
    "install more than 200 jobs",
    "ignore the proxy and certificate variables",
    "exits with 1 when no job file exists",
    "reads at most 64 KiB of a job file",
    "when the path of the Python or of the recorder is not absolute",
    "the error line names what launchd showed last about the job",
    "goes on while the Mac sleeps",
    "and when the Python has no execute bit",
    "read a regular job file only",
    "when the program has no read bit",
    "the user cannot reach a path of the job",
    "the error line ends with the state that launchd showed last",
    "and `, the state of <label> in launchd is not known` after a bootout or a bootstrap call that timed out",
    "A job that launchd still holds keeps its error line",
    "when launchd cannot open the err log of the job",
    "or it is a new file in a folder that the user cannot write or search",
    "when the path of the Python or of the program ends with `/` or `/.`",
    "for an err log that ends with `/` or `/.`, for an err log that is a FIFO, and for an err log that is a link with no target",
]


def test_changelog_exists_with_the_heading_and_the_sections_in_order():
    lines = TEXT.splitlines()
    positions = [lines.index(heading) for heading in HEADINGS]

    assert lines[0] == "# Pitwall — next release (draft)"
    assert positions == sorted(positions)


@pytest.mark.parametrize("change", CHANGES)
def test_changelog_names_each_user_visible_change(change):
    assert change in TEXT


def test_changelog_does_not_say_that_the_status_line_can_take_two_rows():
    # Iteration 28 made the status line fit one row at 80 columns in each state, so the old limitation is false.
    assert "can take two rows" not in TEXT


def test_the_upgrade_notes_say_that_the_login_variables_have_no_effect():
    notes = TEXT.split("## Upgrade notes")[1].split("## Known limitations")[0]

    assert re.search(r"OPENF1_USERNAME.*OPENF1_PASSWORD.*no effect", notes, re.DOTALL)
    assert "`username`" in notes
    assert "`password`" in notes


# The forms are patterns, so that this file holds no literal path or address of its own.
FORBIDDEN_FORMS = {
    "a local path": r"/(Users|home)/",
    "an email address": r"[\w.+-]+@[\w-]+\.[a-z]",
}


@pytest.mark.parametrize("pattern", FORBIDDEN_FORMS.values(), ids=FORBIDDEN_FORMS.keys())
def test_changelog_has_no_local_path_or_email(pattern):
    assert re.search(pattern, TEXT) is None


def test_changelog_has_no_test_count_and_no_commit_sha():
    assert re.search(r"\b[0-9a-f]{7,40}\b", TEXT) is None
    assert "passed" not in TEXT


def test_the_changelog_exit_codes_equal_the_script_exit_codes():
    assert schedule_feed_recorder.EXIT_CODES_TEXT in TEXT


def test_the_changelog_exit_codes_equal_the_refresh_script_exit_codes():
    assert schedule_feed_refresh.EXIT_CODES_TEXT in TEXT
