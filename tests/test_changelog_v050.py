"""The changelog of v0.5.0 names each user-visible change and holds no local path, email, count or sha."""

import re
from pathlib import Path

import pytest
import schedule_feed_recorder
import schedule_feed_refresh

ROOT = Path(__file__).resolve().parents[1]
CHANGELOG = ROOT / "ship" / "changelog" / "v0.5.0.md"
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
    "Each redirect to an address that Pitwall cannot use now shows `load failed` on the season screens. "
    "Before, some of these redirects ended Pitwall with a Python traceback.",
    "A cookie with a character outside ASCII does no harm on the season screens. "
    "In live timing, it ends only the connection that got it. "
    "Before, such a cookie ended Pitwall with a Python traceback.",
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
    "Version 0.4.0 has no tag and no package on PyPI, so this release also holds its changes",
    "The live access to OpenF1 is gone, and the free feed replaces it",
    'the section "Free live timing" below replaces the section "Live access" of those notes',
    "A return to the Live screen starts live timing or the replay again",
    "The limit of 16,000,000 bytes for an OpenF1 answer is gone too",
    "The map caption names the circuit and shows the data time",
    "The live name comes from the feed, and the name of a replay comes from the recording",
    "The map pane needs a terminal of at least 106 columns, and the tower stands alone in a narrower one",
    "An open Keys panel takes columns too, so the pane can hide until you close that panel",
    "The screen follows a resize at once",
    "For its full size, the map needs a terminal of at least 37 rows",
    "a terminal of 24 rows still shows the complete circuit with its caption",
    "`scripts/capture_openf1_session.py` writes each file in one step",
    "the script stops with one error line and the new exit code 4",
    "`scripts/capture_openf1_session.py` refuses `--drivers` without `--plan-only`. "
    "It gives a usage error and exit code 2. Before, the script ignored the option and gave no message.",
    "`scripts/capture_openf1_session.py` refuses `--date-start` without `--date-end`, and `--date-end` without `--date-start`",
    "It also refuses an empty time. It gives a usage error and exit code 2. "
    "Before, the script took both times from the session and gave no message.",
    "`scripts/capture_openf1_session.py` refuses two given times that it cannot use, "
    "for example an end before the start or a text that is no time. "
    "It gives a usage error and exit code 2, and it writes no file. "
    "Before, the script asked OpenF1 for the data, gave exit code 3 "
    "and replaced the `manifest.json` of an earlier capture with an incomplete one.",
    "`scripts/capture_openf1_session.py --plan-only` refuses a `--drivers` list with no number, for example `,`. "
    "It gives a usage error and exit code 2. "
    "Before, the plan had no location address, and the script gave no message.",
    "`scripts/check_wheel.py --dist DIR` checks the two archives in `DIR`: the two file names, the name and the content "
    "of each file in the wheel, the names in the source archive, and the metadata of both. "
    "It installs nothing. The release workflow runs it on the archives that go to PyPI. "
    "Before, no check read these two archives.",
    "The build backend `hatchling` and the packages that it needs have fixed versions in `pyproject.toml`. "
    "The new dependency group `build` puts them into the lock file, so `uv audit` reads them too. "
    "`ship/release-checklist.md` says how to change a version.",
    "The script now changes a time with an offset to UTC. Before, it ignored the offset.",
    "`scripts/derive_circuit_lines.py`, `scripts/make_f1feed_fixture.py` and `scripts/make_session_switch_fixture.py`",
    "write the `--out` file in one step",
    "Each script refuses a folder, a pipe or a device at `--out`",
    "`scripts/make_f1feed_fixture.py` and `scripts/make_session_switch_fixture.py` need the project environment now",
    "`scripts/derive_circuit_lines.py` gives one error line and exit code 3 for an input that it cannot reach",
    "Pitwall does not read the old file `data/pitwall.db`",
    "The new cache is in the user cache folder",
    "uvx --from git+https://github.com/Elessar617/Pitwall pitwall",
    "After that, use `uvx pitwall-f1`",
    "The license line of the package is `MIT AND CC-BY-NC-SA-4.0` now",
    "The code keeps the MIT license",
    "you cannot use this data for a commercial purpose",
    "The new file `LICENSE-DATA.md` names the data files and images that hold data of another project",
    "A new data file or image in `src/pitwall`, `tests/fixtures` or `www/assets` needs a row in `LICENSE-DATA.md`",
    "The table definitions in `tests/fixtures/schema/` need no row",
    "The option `--refresh-interval` is gone",
    "`unrecognized arguments: --refresh-interval`",
]
# The limitations of v0.4.0 that are still true, the old recordings, and the check that no person did yet.
LIMITATIONS = [
    "The strategy game plays on a replay.",
    "A second game after a game that ended needs a restart of the app.",
    "A bad row of the cache shows `load failed`. This state stays until the user deletes the cache file.",
    "Do not install `pitwall-f1` and the other PyPI project `pitwall` in one environment.",
    "Pitwall needs a terminal. Without a terminal it does not stop on its own.",
    "A recording from before this release holds no circuit name",
    "The same is true for a capture with both `--date-start` and `--date-end`",
    "set `circuit_short_name` in the `manifest.json` of the recording",
    "Use Latin letters, because the caption shows no other letters",
    "No person did the live checklist at a real session yet.",
]


def test_changelog_exists_with_the_heading_and_the_sections_in_order():
    lines = TEXT.splitlines()
    positions = [lines.index(heading) for heading in HEADINGS]

    assert lines[0] == "# Pitwall v0.5.0 — Free live timing"
    assert positions == sorted(positions)


def test_the_two_sections_that_the_first_paragraph_names_exist():
    old = (ROOT / "ship" / "changelog" / "v0.4.0.md").read_text(encoding="utf-8")

    assert "### Free live timing" in TEXT.splitlines()
    assert "### Live access" in old.splitlines()


@pytest.mark.parametrize("change", CHANGES)
def test_changelog_names_each_user_visible_change(change):
    assert change in TEXT


@pytest.mark.parametrize("limitation", LIMITATIONS)
def test_the_known_limitations_name_each_open_limit(limitation):
    assert limitation in TEXT.split("## Known limitations")[1]


def test_the_changelog_does_not_say_that_a_map_caption_is_wrong():
    # Both statements were true before the map caption took its name from the feed or from the recording.
    assert "Montreal" not in TEXT
    assert "does not name the circuit" not in TEXT


def test_the_changelog_names_no_subscription():
    # The limitation "Live data needs an OpenF1 subscription." of v0.4.0 is false since live data is free.
    assert "subscription" not in TEXT


def test_each_link_into_the_repository_names_a_file_that_exists():
    links = re.findall(r"\(https://github\.com/Elessar617/Pitwall/blob/main/([^)\s]+)\)", TEXT)

    assert links == ["ship/changelog/v0.4.0.md", "ship/live-validation-checklist.md"]
    assert [link for link in links if not (ROOT / link).is_file()] == []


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
