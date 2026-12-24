"""The docs say that live timing and the estimated map are free, and the live checklist names each feed text."""

import json
import re
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from statistics import median
from urllib.parse import urlparse

import pytest

from pitwall.f1feed import FeedPolicy, FeedRefusedError
from pitwall.f1feed.client import BASE_URL
from pitwall.feedsource import notices
from pitwall.feedsource.sessions import LEAD_S
from pitwall.screens.live_timing import MAP_MIN_SPLIT_WIDTH
from pitwall.trackmodel.estimate import STALE_S

ROOT = Path(__file__).resolve().parent.parent
FREE = "Live timing and the estimated track map are free. Pitwall needs no account and no login."
EST = "The car positions on the map are estimates."
YAS = "Only the Yas Marina circuit has map data."
CLOSE = "F1 does not document this feed for other programs, so F1 can change or close it."
PHRASES = (FREE, EST, YAS, CLOSE)
FORBIDDEN = (
    "OpenF1 subscription",
    "OPENF1_USERNAME",
    "OPENF1_PASSWORD",
    "once every 15 seconds",
    "requests per minute",
)
OLD_LOGIN_PATTERN = re.compile(
    r"OPENF1_USERNAME|OPENF1_PASSWORD|OpenF1 subscription|OpenF1 login|requests per minute|once every 15 seconds"
    r"|api\.openf1\.org|Keychain"
)
# The one sentence of a public page that may name a login or an account: it says that Pitwall needs neither.
NO_LOGIN = "Pitwall needs no account and no login."
# A word that asks a user to log in, to hold an account, to give a key, a secret or a token, to register or to pay.
# A word list cannot catch each phrasing, so the exact-string checks (FORBIDDEN, OLD_LOGIN_PATTERN) stay.
# A bare "key" or "license" is not a guarded word, because the pages name key bindings and the MIT license.
# A false hit fails the page test loudly. Then give the page a new phrasing. FALSE_HITS pins the known false hits.
LOGIN_OR_PAYMENT = re.compile(
    r"\blog(ged|ging)?[- ]?(in|into|on)s?\b|\bsign(ed|ing)?[- ]?(in|into|on|up)s?\b|\baccounts?\b|\bpasswords?\b"
    r"|\bcredentials?\b|\bsubscri\w*|\bpa(id|ying|ys?|yments?|ywall(s|ed)?)\b|\bbuy(s|ing)?\b|\bpurchas\w*"
    r"|\b(api|access|licen[cs]e)[- ]?keys?\b|\bsecrets?\b|\bregist(er(s|ed|ing)?|rations?)\b|\bauthenticat\w*"
    r"|\btokens?\b|\bpremium\b",
    re.IGNORECASE,
)
# Each phrasing that asks a user for a login, a key or a payment, and the words that the guard must find in it.
ASKS: dict[str, list[str]] = {
    "Log in to see the timing.": ["Log in"],
    "Use the log-in page.": ["log-in"],
    "Stay logged in.": ["logged in"],
    "After logging in, open the map.": ["logging in"],
    "Log into the service.": ["Log into"],
    "Log on to the service.": ["Log on"],
    "Pitwall needs a login.": ["login"],
    "The logins expire.": ["logins"],
    "Sign in first.": ["Sign in"],
    "Sign-in is required.": ["Sign-in"],
    "Sign into Pitwall.": ["Sign into"],
    "Sign on with your name.": ["Sign on"],
    "Sign up for free.": ["Sign up"],
    "Stay signed in.": ["signed in"],
    "After signing up, open the app.": ["signing up"],
    "Open the signup page.": ["signup"],
    "The sign-ups close at noon.": ["sign-ups"],
    "Make an account.": ["account"],
    "Enter your password.": ["password"],
    "Store your credentials.": ["credentials"],
    "Register to continue.": ["Register"],
    "Registration is required.": ["Registration"],
    "Only registered users see the timing.": ["registered"],
    "Finish registering to see the map.": ["registering"],
    "Each user registers first.": ["registers"],
    "Complete both registrations first.": ["registrations"],
    "Authenticate first.": ["Authenticate"],
    "Start a subscription.": ["subscription"],
    "This is a paid feature.": ["paid"],
    "You pay once.": ["pay"],
    "It pays for the server.": ["pays"],
    "After paying, start the app.": ["paying"],
    "Add a payment method.": ["payment"],
    "Two payments a year.": ["payments"],
    "The data is behind a paywall.": ["paywall"],
    "The data is paywalled.": ["paywalled"],
    "Buy a licence.": ["Buy"],
    "After buying a pass, open the app.": ["buying"],
    "Purchase the live data.": ["Purchase"],
    "Enter your API key.": ["API key"],
    "Set the api-key value.": ["api-key"],
    "Use the access key.": ["access key"],
    "Paste your licence key.": ["licence key"],
    "Paste your license key.": ["license key"],
    "Enter your secret key.": ["secret"],
    "Provide an API secret.": ["secret"],
    "Paste your API secrets.": ["secrets"],
    "Use your token.": ["token"],
    "Premium tier only.": ["Premium"],
}
# The approved sentence, and plain sentences that share letters with a guarded word. The guard must find no word.
PLAIN = (
    NO_LOGIN,
    "The log interval is 5 s.",
    "A catalog in JSON.",
    "Pitwall is free. License: MIT.",
    "The design of the map.",
    "Each design in this list.",
    "The signal of the car.",
    "A sign inside the garage.",
    "Each pit stop and each pair of cars.",
    "The payload of a message.",
    "Install it from the package registry.",
    "Press a key to see the keys.",
)
# Sentences that ask for nothing but hold a guarded word. Each one fails the page test, so the page needs a new
# phrasing. A change of the pattern that drops one of these hits fails a test, so the trade-off stays visible.
FALSE_HITS: dict[str, list[str]] = {
    "Pay attention to the flags.": ["Pay"],
    "An early stop pays off.": ["pays"],
    "This accounts for the lag.": ["accounts"],
    "Pitwall subscribes to the timing topics.": ["subscribes"],
    "A token bucket limits the requests.": ["token"],
    "Pitwall needs no authentication.": ["authentication"],
    "The secret to tyre warm-up is pace.": ["secret"],
}
LIVE_PAGES = ("www/getting-started.md", "www/features/live.md")
CHECKLIST_NAME = "ship/live-validation-checklist.md"
DATA_HEAD = datetime(2026, 12, 4, 13, 45, 38, tzinfo=UTC)
# The sample value of each placeholder in a text of notices.
SAMPLES: dict[str, dict[str, str]] = {
    "WAITING": {"session_name": "Practice 2"},
    "RESTARTING": {"n": "1", "m": "3"},
    "STOP_REFUSED": {"exc": str(FeedRefusedError(403))},
    "UPCOMING": {"label": "Race", "race_name": "Abu Dhabi Grand Prix", "start": "2026-12-06 13:00"},
}
FIXED_NAMES = (
    "CONNECTING",
    "STOP_PROTOCOL",
    "STOP_TOO_LARGE",
    "STOP_DROPPED",
    "NO_SCHEDULE",
    "NO_SESSION",
    "MAP_TITLE_ESTIMATED",
    "MAP_NO_CIRCUIT",
    "MAP_LAYOUT",
    "MAP_BAD_DATA",
)


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def _page(name: str) -> str:
    """The text of a tracked page with each run of white space as one space, so a line break hides no sentence."""
    return " ".join(_read(name).split())


def _constant_names() -> set[str]:
    return {name for name, value in vars(notices).items() if name.isupper() and isinstance(value, str)}


def _section(text: str, heading: str) -> str:
    """Return the text from a heading line to the next heading of the same level."""
    start = text.index(heading)
    end = text.find("\n## ", start + len(heading))
    return text[start:] if end == -1 else text[start:end]


def test_the_readme_says_live_is_free():
    readme = _read("README.md")
    page = _page("README.md")

    assert "\n## Live data is free\n" in readme
    assert [phrase for phrase in PHRASES if phrase not in page] == []
    assert [text for text in FORBIDDEN if text in page] == []
    assert "Past sessions of 2023 and later are free without a login" not in page


def test_the_readme_names_the_feed_as_a_source():
    section = " ".join(_section(_read("README.md"), "## Data sources").split())

    assert "F1 live-timing feed" in section
    assert "live timing and the estimated map" in section
    assert "OpenF1" in section
    assert "recorded replay" in section


@pytest.mark.parametrize("name", LIVE_PAGES)
def test_each_site_page_about_live_mode_says_it_is_free(name):
    page = _page(name)

    assert [phrase for phrase in PHRASES if phrase not in page] == []
    assert [text for text in FORBIDDEN if text in page] == []


def test_the_site_index_says_live_is_free():
    page = _page("www/index.md")

    assert "free F1 live-timing feed" in page
    assert "subscription" not in page


def test_the_credits_name_the_feed():
    page = _page("www/reference/credits.md")

    assert "F1 live-timing feed" in page
    assert "requests per minute" not in page


def test_the_roadmap_row_names_the_feed_path():
    text = _read("ROADMAP.md")
    (row,) = [line for line in text.splitlines() if line.startswith("| Check at a real live session |")]
    (speed,) = [line for line in text.splitlines() if line.startswith("- **The speed of the official feeds.**")]

    assert "free feed" in row
    assert "subscription" not in text
    assert "scripts/live_probe.py" not in text
    assert "OpenF1" not in speed
    assert "arrives later" not in speed


def test_the_dev_log_says_live_mode_is_free_now():
    text = _read("www/dev-log.md")
    (paragraph,) = [block for block in text.split("\n\n") if block.startswith("Genuinely-live mode")]
    paragraph = " ".join(paragraph.split())

    assert "This changed in v0.5.0: `--live` now reads the free F1 live-timing feed and needs no login" in paragraph
    assert "logs in to OpenF1" not in paragraph
    assert "OpenF1's location stream is dense enough to draw a track on its own" in text


def test_the_dev_log_names_the_circuit_outline_that_ships():
    blocks = [" ".join(block.split()) for block in _read("www/dev-log.md").split("\n\n")]
    (paragraph,) = [block for block in blocks if "Where cars have driven *is* the track." in block]

    assert "There is no circuit map in this repo" not in paragraph
    changed = "This changed for live mode in v0.5.0: the package now ships the outline of one circuit, Yas Marina"
    assert changed in paragraph


def _checklist_rows() -> list[str]:
    """Return the first backticked cell of each table row of the checklist."""
    cells = [line.strip().strip("|").split("|") for line in _read(CHECKLIST_NAME).splitlines() if line.startswith("|")]
    return [row[1].strip().strip("`") for row in cells if len(row) >= 3 and row[1].strip().startswith("`")]


def _expected_texts() -> list[str]:
    texts = [getattr(notices, name) for name in FIXED_NAMES]
    texts += [getattr(notices, name).format(**sample) for name, sample in SAMPLES.items()]
    texts += [notices.data_status(DATA_HEAD, age_s, "Practice 2") for age_s in (5.0, 130.0)]
    return texts


def test_the_checklist_names_each_feed_text():
    rows = _checklist_rows()

    assert _constant_names() == {*FIXED_NAMES, *SAMPLES}
    assert [text for text in _expected_texts() if text not in rows] == []


def _item(title: str) -> str:
    """Return the text of the numbered item with this title."""
    (item,) = re.findall(rf"^\d+\. \*\*{re.escape(title)}\*\*: (.+)$", _read(CHECKLIST_NAME), re.MULTILINE)
    return item


def test_the_data_status_item_says_when_the_word_stale_shows_and_where():
    item, minutes = _item("Data status"), notices.STALE_AFTER_S // 60
    (row,) = [line for line in _read(CHECKLIST_NAME).splitlines() if line.startswith("| Quiet feed |")]

    assert notices.data_status(DATA_HEAD, notices.STALE_AFTER_S, "Practice 2").endswith(" · Practice 2 · stale")
    assert "Make sure that the age goes back to 0 seconds at each change." in item
    assert f"pauses for {minutes} minutes or more. The word then stands after the session name." in item
    assert f"The last change is {minutes} minutes old or older. The word `stale` stands after the session name." in row


def test_the_data_status_item_names_the_time_between_two_heartbeats_of_the_feed():
    recording = _read("tests/fixtures/f1feed/practice-2-trimmed.txt").splitlines()
    changes = [json.loads(line).get("arguments", [""]) for line in recording]
    times = [datetime.fromisoformat(change[2]) for change in changes if change[0] == "Heartbeat"]

    (named_s,) = re.findall(r"The feed sends a heartbeat about every (\d+) seconds", _item("Data status"))

    assert round(median((late - early).total_seconds() for early, late in pairwise(times))) == int(named_s)


def test_the_session_item_says_when_a_session_opens():
    item = _item("Session choice")

    assert "Make sure that the status line names the open session." in item
    assert f"A session opens {LEAD_S // 60} minutes before its start time." in item
    assert "When no session is open, the status line must show the start time of the next session." in item
    assert (
        f"The text `{notices.CONNECTING}` can be too short to see, "
        "because it shows only while Pitwall reads the schedule."
    ) in item


def test_the_live_page_says_when_a_session_opens():
    page = _page("www/features/live.md")

    opens = f"A session opens {LEAD_S // 60} minutes before its start time."
    assert f"{opens} Until then, the screen shows the next session and its start time." in page


def test_the_map_item_says_which_cars_have_a_marker_and_how_wide_the_terminal_must_be():
    item = _item("Estimated map")

    assert (
        f"Use a terminal of at least {MAP_MIN_SPLIT_WIDTH} columns, because a narrower one shows no map pane." in item
    )
    assert "Wait for 1 minute, then make sure that each car that runs on the track has a marker." in item
    assert "Cars in the same cell show as one marker. A car gets its first marker when it passes a timing line." in item
    assert f"A car that passes no timing line for {STALE_S / 60:g} minutes" in item
    assert "At any other circuit the pane must show a text and no outline, and the tower must still work." in item


def test_the_status_item_says_that_the_table_holds_examples():
    item = _item("Status texts")

    assert "has the form of one text in the table below" in item
    assert "The times, the names and the numbers in the table are examples." in item
    assert "| Expected Status Text (Example) |" in _read(CHECKLIST_NAME)


def test_the_status_item_says_what_a_tower_view_and_a_long_name_change_in_the_data_status():
    item, start = _item("Status texts"), "Live · data to"
    late, view = notices.STALE_AFTER_S, "lead fight"

    for age_s in (5.0, late, 60.0 * late):
        text = notices.data_status(DATA_HEAD, age_s, "Practice 2", view)
        assert (text.startswith(f"{start} "), text.endswith(view), "Practice 2" in text) == (True, True, False)
    assert "Sprint Quali… · stale" in notices.data_status(DATA_HEAD, late, "Sprint Qualifying")
    assert (
        f"With another tower view (key `v`), a text that starts with `{start}` ends with the name of the view." in item
    )
    assert "A session name that does not fit in the line ends with `…` or is absent." in item


def test_the_return_item_gives_more_time_than_the_client_gives_to_one_answer():
    item = _item("Return to the Live screen")

    assert 60 * _minutes(item) > FeedPolicy().answer_deadline_s
    assert "Pitwall connects to the feed again, and the feed sends its complete state at once." in item
    assert "can be too short to see" in item


def test_the_checklist_names_the_feed_host_and_no_old_login():
    checklist = _read(CHECKLIST_NAME)
    host = urlparse(BASE_URL).hostname

    assert host is not None
    assert host in checklist
    assert [text for text in ("OPENF1_", "api.openf1.org", "Keychain", "live_probe") if text in checklist] == []


def test_the_checklist_has_the_return_to_the_live_screen_item():
    item = re.search(r"^\d+\. \*\*Return to the Live screen\*\*: (.+)$", _read(CHECKLIST_NAME), re.MULTILINE)

    assert item is not None
    assert "Press `s`, then `l`." in item.group(1)
    assert "`Connecting to live session…`" in item.group(1)


def _drill() -> dict[str, str]:
    """Return the text of each step of the failure drill, by the title of the step."""
    section = _section(_read(CHECKLIST_NAME), "## Failure drill")
    return dict(re.findall(r"^\d+\. \*\*(.+?)\*\*: (.+)$", section, re.MULTILINE))


def _minutes(step: str) -> int:
    """Return the one time limit of a step."""
    (minutes,) = re.findall(r"within (\d+) minutes?\b", step)
    return int(minutes)


def test_the_drill_says_that_a_long_loss_stops_live_timing():
    drill = _drill()

    assert list(drill) == ["Short network loss", "Long network loss", "Connect the network again", "Leave and return"]
    assert (
        "Press no key. Make sure that the age in the status line goes back to a few seconds"
        in drill["Short network loss"]
    )
    assert "Make sure that the age in the status line grows." in drill["Long network loss"]
    assert 'the text of the row "Stop, connection lost"' in drill["Long network loss"]
    assert "a toast shows the same text. The tower and the map stay on the screen." in drill["Long network loss"]
    assert (
        "Make sure that the stop text stays. Pitwall does not connect to the feed again on its own after a stop."
        in drill["Connect the network again"]
    )
    assert (
        "Press `s`, then `l`. Make sure that the tower shows again, with a new data time and an age of a few seconds."
        in drill["Leave and return"]
    )


def test_the_drill_waits_longer_than_the_limits_of_the_client():
    policy, drill = FeedPolicy(), _drill()
    # A silent loss ends at the read timeout. The last attempt starts before the outage limit and can wait for an answer.
    longest_stop_s = policy.read_timeout_s + policy.outage_timeout_s + policy.answer_deadline_s
    # After a short loss the network works again, so the first attempt gets its answers.
    longest_return_s = policy.read_timeout_s + policy.backoff_base_s + policy.answer_deadline_s

    assert longest_stop_s <= 60 * _minutes(drill["Long network loss"])
    assert longest_return_s <= 60 * _minutes(drill["Short network loss"])


def test_the_short_loss_ends_before_a_stop_and_the_wait_after_a_stop_is_longer_than_each_pause():
    policy, drill = FeedPolicy(), _drill()
    (loss_s,) = re.findall(r"for (\d+) seconds", drill["Short network loss"])
    (wait_min,) = re.findall(r"wait for (\d+) minutes?\b", drill["Connect the network again"])
    # With no network, each attempt can fail at once. Then only the pauses between the attempts delay the stop.
    pauses = [min(policy.backoff_base_s * 2**n, policy.backoff_cap_s) for n in range(policy.max_attempts - 1)]

    assert int(loss_s) < sum(pauses)
    # A client that still tries connects after the longest pause and gets its answer before the deadline.
    assert 60 * int(wait_min) >= policy.backoff_cap_s + policy.answer_deadline_s


def test_the_drill_does_not_ask_for_the_word_stale():
    # The client can stop before the age gets to the limit of the word, so the word can show or not.
    limit = f"The word `stale` shows before the stop only when the age gets to {notices.STALE_AFTER_S // 60} minutes."

    assert limit in _drill()["Long network loss"]
    assert FeedPolicy().read_timeout_s < notices.STALE_AFTER_S


def _public_pages() -> list[str]:
    names = ["README.md", "ROADMAP.md", CHECKLIST_NAME]
    names += sorted(str(path.relative_to(ROOT)) for path in (ROOT / "www").rglob("*.md") if path.name != "dev-log.md")
    return names


def test_no_public_page_names_the_old_login():
    pages = _public_pages()

    assert len(pages) >= 9
    assert [name for name in pages if OLD_LOGIN_PATTERN.search(_read(name))] == []


def _login_or_payment_words(text: str) -> list[str]:
    """Return each word of the text that asks for a login, a key or a payment, outside the approved sentence."""
    return [match.group(0) for match in LOGIN_OR_PAYMENT.finditer(text.replace(NO_LOGIN, ""))]


def test_no_public_page_asks_for_a_login_or_a_payment():
    pages = _public_pages()

    found = [f"{name}: {word}" for name in pages for word in _login_or_payment_words(_page(name))]

    assert len(pages) >= 9
    assert found == []


@pytest.mark.parametrize(("sentence", "words"), ASKS.items(), ids=list(ASKS))
def test_the_guard_finds_each_word_that_asks_for_a_login_or_a_payment(sentence, words):
    assert _login_or_payment_words(sentence) == words


@pytest.mark.parametrize("sentence", PLAIN)
def test_the_guard_finds_no_word_in_a_plain_sentence(sentence):
    assert _login_or_payment_words(sentence) == []


@pytest.mark.parametrize(("sentence", "words"), FALSE_HITS.items(), ids=list(FALSE_HITS))
def test_the_guard_flags_each_known_false_hit(sentence, words):
    assert _login_or_payment_words(sentence) == words


def test_no_public_page_states_the_old_request_rate():
    pages = ["README.md", *sorted(str(path.relative_to(ROOT)) for path in (ROOT / "www").rglob("*.md"))]

    assert len(pages) >= 8
    assert [name for name in pages if "one request per second" in _page(name)] == []


REFRESH_SENTENCE = "The unattended recorder for the free feed is `scripts/schedule_feed_recorder.py`. Run `uv run python scripts/schedule_feed_refresh.py install` one time. A launchd job then installs the recorder jobs every 3 hours, so no person runs `install` before a race weekend."
# One line for each limit of the refresh job. The checklist holds each line in its quote block.
REFRESH_LINES = {
    "C1": "The refresh job runs every 3 hours, at 00:00, 03:00, 06:00, 09:00, 12:00, 15:00, 18:00 and 21:00 local time, and each time the macOS user session starts. The first run starts when `install` ends, and the recorder jobs of the next 7 days then appear with no other command. A week with no session gives no job.",
    "C2": "A launch agent runs only while the macOS user session of its user is open. The Mac must be on and awake, with that user session open, at the start time of each session.",
    "C3": "Do not run `scripts/schedule_feed_recorder.py install` by hand at the same time as the refresh job, for example in the first minute after `scripts/schedule_feed_refresh.py install`. Two runs at the same time can leave one job half installed. The next run puts it right.",
    "C4": "A run plans a session again when its recorder stopped early and the window of the session is still open. The new recorder adds to `raw-1.txt` and `log.txt` of the same folder and replaces `summary.json`.",
    "C5": "To stop all jobs, run `uv run python scripts/schedule_feed_refresh.py uninstall` first, and then `uv run python scripts/schedule_feed_recorder.py uninstall`. The refresh `uninstall` also removes the job of the refresh selftest.",
    "C6": "To prove that a launchd job can load a recorder job, run `uv run python scripts/schedule_feed_refresh.py selftest`. The out log `data/live-validation/feed/logs/dev.pitwall.feed-refresh.selftest.out.log` then holds one row, and the recorder selftest job records for 60 seconds and removes itself.",
    "C7": "If `status` shows `runnable` as false and exits with 1, the project Python, the scheduler or the log folder of the refresh job is gone, the Python or the scheduler is a folder, a FIFO or a device, a path of the job is not absolute, the Python has no execute bit, the scheduler has no read bit, the user cannot reach a path of the job, the path of the Python, of the scheduler or of the err log ends with `/` or `/.`, or the err log is a folder, a FIFO, a link with no target, a file that the user cannot write, or a new file in a folder that the user cannot write. Run `uv sync` in the checkout when the Python is gone. Run `uv run python scripts/schedule_feed_refresh.py install` again for the log folder. It makes the folder again and loads the job again. Run the same command again when the path of the Python, of the scheduler or of the err log ends with `/` or `/.`. It writes the job file again. Remove or move an err log that is a folder, a FIFO or a link with no target. The command `install` does not do it. After that, `status` shows the job as runnable. Give the user the write bit for an err log or a log folder that the user cannot write. If `status` shows `loaded` as false or the error `not installed`, it also exits with 1, and the job does not run. Run `uv run python scripts/schedule_feed_refresh.py install` to load it.",
    "C8": "The refresh job runs the code of this checkout at each run. After a checkout of a branch that has no `scripts/schedule_feed_recorder.py`, each run fails, and the err log `data/live-validation/feed/logs/dev.pitwall.feed-refresh.err.log` holds the error. Check out the branch with the two scripts again, or run `uv run python scripts/schedule_feed_refresh.py uninstall` from a checkout that has them.",
}


def test_the_roadmap_and_the_checklist_name_the_refresh_command():
    roadmap = _read("ROADMAP.md")
    checklist = _read("ship/live-validation-checklist.md")
    (row,) = [line for line in roadmap.splitlines() if line.startswith("| Check at a real live session |")]

    assert "iteration 27" not in roadmap
    assert "iteration 27" not in checklist
    assert REFRESH_SENTENCE in row
    assert REFRESH_SENTENCE in checklist
    assert "The next live sessions are in the 2027 season." in row
    assert "4 to 6 December" not in row


@pytest.mark.parametrize("line", REFRESH_LINES.values(), ids=REFRESH_LINES.keys())
def test_the_checklist_states_the_limits_of_the_refresh_job(line):
    assert f"> {line}" in _read("ship/live-validation-checklist.md").splitlines()


def test_the_checklist_holds_the_refresh_sentence_and_the_lines_in_one_quote_block_in_order():
    lines = _read("ship/live-validation-checklist.md").splitlines()
    (start,) = [number for number, line in enumerate(lines) if REFRESH_SENTENCE in line]
    block = lines[start + 1 : start + 1 + len(REFRESH_LINES)]

    assert lines[start].startswith("> ")
    assert block == [f"> {line}" for line in REFRESH_LINES.values()]
