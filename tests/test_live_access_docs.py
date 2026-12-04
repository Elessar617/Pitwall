"""The README and the live checklist state the login, the limits and every new status string (iteration 17)."""

import re
from pathlib import Path

import pytest
from live_probe_checks import classify_status

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
CHECKLIST = (ROOT / "ship" / "live-validation-checklist.md").read_text(encoding="utf-8")

OLD_STATUSES = {
    "Connecting to live session…": "connecting",
    "No live session — start pitwall with --live or --replay <fixtures-dir>.": "not_live",
    "Live: Race — waiting for data…": "waiting",
    "Live · data to 20:32:29 UTC": "ticking",
    "Live · data to 20:32:29 UTC · retrying (1)": "ticking",
    "Live ended · data to 20:32:29 UTC": "ended",
    "Live unavailable — could not reach OpenF1.": "unreachable",
    "Live unavailable — no session found.": "no_session",
    "Live: Race has not started — begins 19:00 UTC.": "upcoming",
    "Live unavailable — latest session (Race) ended 21:00 UTC.": "session_ended",
}
NEW_STATUSES = {
    "Live unavailable — OpenF1 refused access (HTTP 401). "
    "Live data needs an OpenF1 subscription: set OPENF1_USERNAME and OPENF1_PASSWORD.": "refused",
    "Live unavailable — OpenF1 refused access (HTTP 403). Check that the account has an OpenF1 subscription.": "refused",
    "Live unavailable — OpenF1 login failed (HTTP 401). Check OPENF1_USERNAME and OPENF1_PASSWORD.": "login_failed",
    "Live unavailable — OpenF1 login failed (HTTP 500).": "login_failed",
    "Live stopped — OpenF1 refused access (HTTP 403).": "stopped_refused",
    "Live stopped — OpenF1 login failed (HTTP 401).": "stopped_refused",
}


def table_strings() -> list[str]:
    """The status string of each row of the verification table: the first backticked cell."""
    rows = [line for line in CHECKLIST.splitlines() if line.startswith("| ") and "`" in line]
    found = []
    for row in rows:
        cells = [cell.strip() for cell in row.strip("|").split("|")]
        if len(cells) >= 3 and cells[1].startswith("`") and cells[1].endswith("`"):
            found.append(cells[1].strip("`"))
    return found


@pytest.mark.parametrize("text", list(NEW_STATUSES))
def test_checklist_table_holds_each_new_status_verbatim(text):
    assert text in table_strings()


@pytest.mark.parametrize(("text", "state"), list(OLD_STATUSES.items()))
def test_checklist_table_keeps_each_old_status_byte_for_byte(text, state):
    assert text in table_strings()
    assert classify_status(text) == state


def test_every_checklist_table_string_has_a_probe_state():
    strings = table_strings()

    assert len(strings) == 16
    assert [text for text in strings if classify_status(text) is None] == []


def test_request_rate_item_states_the_new_interval_and_limits():
    assert "15.0 seconds" in CHECKLIST
    assert "six streams" in CHECKLIST
    assert "tick 0 sends at most 8 requests" in CHECKLIST
    assert "30 requests per minute and 3 requests per second" in CHECKLIST
    assert "10.0 seconds" not in CHECKLIST
    assert "approximately 0.8 requests per second" not in CHECKLIST


def test_unattended_run_section_names_the_login_variables_and_exit_code_two():
    section = CHECKLIST[CHECKLIST.index("## Unattended run") :]

    assert "OPENF1_USERNAME" in section
    assert "OPENF1_PASSWORD" in section
    assert "exits with code 2 when only one of the two is set" in section


def test_http_401_note_says_a_login_run_does_not_end_with_four():
    assert "A run with a login ends with 0, 1 or 3, and not with 4, when the account has the subscription." in CHECKLIST


def test_checklist_has_the_return_to_the_live_screen_item():
    item = re.search(r"^6\. \*\*Return to the Live screen\*\*: (.+)$", CHECKLIST, re.MULTILINE)

    assert item is not None
    assert "Press `s`, then `l`." in item.group(1)
    assert "`Connecting to live session…`" in item.group(1)


def test_readme_states_the_subscription_the_login_and_the_request_rate():
    refusal = (
        "Live unavailable — OpenF1 refused access (HTTP 401). "
        "Live data needs an OpenF1 subscription: set OPENF1_USERNAME and OPENF1_PASSWORD."
    )

    assert "Live data needs an OpenF1 subscription." in README
    assert refusal in README
    assert "Past sessions of 2023 and later are free without a login" in README
    assert "https://openf1.org/docs/" in README
    assert "export OPENF1_USERNAME=" in README
    assert "export OPENF1_PASSWORD=" in README
    assert "Set both or neither." in README
    assert "from the environment only" in README
    assert "It writes nothing to disk" in README
    assert "once every 15 seconds" in README
    assert "30 requests per minute and 3 requests per second" in README


def _page(name: str) -> str:
    """The text of a tracked page with each run of white space as one space, so a line break hides no sentence."""
    return " ".join((ROOT / name).read_text(encoding="utf-8").split())


@pytest.mark.parametrize("name", ["www/getting-started.md", "www/features/live.md"])
def test_each_site_page_about_live_mode_states_the_subscription_and_the_login(name):
    text = _page(name)

    assert "Live data needs an OpenF1 subscription" in text
    assert "OPENF1_USERNAME" in text
    assert "OPENF1_PASSWORD" in text


@pytest.mark.parametrize("name", ["www/features/live.md", "www/reference/credits.md"])
def test_each_site_page_about_the_request_rate_states_the_interval(name):
    assert "once every 15 seconds" in _page(name)


def test_no_public_page_states_the_old_request_rate():
    pages = ["README.md", *sorted(str(path.relative_to(ROOT)) for path in (ROOT / "www").rglob("*.md"))]

    assert len(pages) >= 8
    assert [name for name in pages if "one request per second" in _page(name)] == []


def _utf8_sentences(text: str) -> list[str]:
    """Each sentence of the text that names UTF-8."""
    return [s for s in re.split(r"(?<=\.)\s+", text) if "UTF-8" in s]


def test_readme_says_a_login_value_that_is_not_utf8_ends_the_start_with_code_two():
    (sentence,) = _utf8_sentences(README)

    assert "OPENF1_USERNAME" in sentence
    assert "OPENF1_PASSWORD" in sentence
    assert "code 2" in sentence


def test_unattended_run_says_a_login_value_that_is_not_utf8_exits_with_two():
    section = CHECKLIST[CHECKLIST.index("## Unattended run") :]
    (sentence,) = _utf8_sentences(section)

    assert "OPENF1_USERNAME" in sentence
    assert "OPENF1_PASSWORD" in sentence
    assert "exits with 2" in sentence
