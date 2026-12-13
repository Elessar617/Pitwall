"""The fixed texts of the Live screen (SPEC 23, criteria 12 and 13)."""

import unicodedata
from datetime import UTC, datetime, timedelta, timezone

import pytest
from rich._unicode_data import load
from rich._unicode_data._versions import VERSIONS
from rich.cells import cell_len, get_character_cell_size

from pitwall.f1feed import FeedDroppedError, FeedError, FeedProtocolError, FeedRefusedError, FeedTooLargeError
from pitwall.feedsource import notices
from pitwall.feedsource.notices import STATUS_NAME_CELLS, _cells, data_status, format_age, notice_for
from pitwall.textsafe import without_control

PINNED = {
    "CONNECTING": "Connecting to live session…",
    "WAITING": "Live: {session_name} — waiting for data…",
    "RESTARTING": "Live: the feed sent data that Pitwall cannot read. Restarting with a new snapshot ({n} of {m}).",
    "STOP_PROTOCOL": "Live stopped — the feed keeps sending data that Pitwall cannot read. F1 may have changed the feed.",
    "STOP_REFUSED": "Live stopped — {exc}",
    "STOP_TOO_LARGE": "Live stopped — the feed sent more data than Pitwall accepts.",
    "STOP_DROPPED": (
        "Live stopped — Pitwall lost the feed connection too many times. Leave and open the Live screen again to retry."
    ),
    "NO_SCHEDULE": "Live unavailable — could not load the season schedule.",
    "NO_SESSION": "Live unavailable — no upcoming session in the season schedule.",
    "UPCOMING": "Live: {label} ({race_name}) has not started — begins {start} UTC.",
    "MAP_TITLE_ESTIMATED": "Track · positions estimated",
    "MAP_NO_CIRCUIT": "No estimated map. Pitwall has no data for this circuit.",
    "MAP_LAYOUT": "No estimated map. The feed does not show the mini-sector layout that Pitwall has for this circuit.",
    "MAP_BAD_DATA": "No estimated map. The circuit data in Pitwall is not valid.",
}


@pytest.mark.parametrize("name", sorted(PINNED))
def test_every_fixed_text_equals_its_pinned_literal(name):
    assert getattr(notices, name) == PINNED[name]


def test_the_stop_text_of_a_dropped_feed_has_no_count():
    assert "{" not in notices.STOP_DROPPED
    assert notice_for(FeedDroppedError(0)) == notice_for(FeedDroppedError(5)) == PINNED["STOP_DROPPED"]


def test_notice_for_maps_each_feed_error_through_the_table():
    assert notice_for(FeedProtocolError("x")) == PINNED["STOP_PROTOCOL"]
    assert notice_for(FeedTooLargeError()) == PINNED["STOP_TOO_LARGE"]
    assert notice_for(FeedDroppedError(3)) == PINNED["STOP_DROPPED"]
    assert notice_for(FeedRefusedError(404)) == "Live stopped — The feed refused the request with status 404."


def test_notice_for_rejects_an_error_that_the_table_does_not_name():
    with pytest.raises(TypeError):
        notice_for(FeedError("other"))


def test_refusal_text_names_the_restriction_for_401_and_403_only():
    restricted = "F1 may have restricted the free feed"

    assert restricted in notice_for(FeedRefusedError(401))
    assert restricted in notice_for(FeedRefusedError(403))
    assert restricted not in notice_for(FeedRefusedError(404))


def test_notices_hold_no_url_or_token():
    texts = [getattr(notices, name) for name in PINNED] + [
        notice_for(FeedProtocolError("secret-payload")),
        notice_for(FeedRefusedError(401)),
        notice_for(FeedTooLargeError()),
        notice_for(FeedDroppedError(2)),
    ]

    for text in texts:
        lowered = text.lower()
        assert "http" not in lowered
        assert "token" not in lowered
        assert "livetiming" not in lowered
        assert "secret-payload" not in lowered


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (0, "0 s"),
        (59, "59 s"),
        (59.9, "59 s"),
        (60, "1 min 00 s"),
        (125, "2 min 05 s"),
        (3_599, "59 min 59 s"),
        (3_600, "1 h 00 min"),
        (7_384, "2 h 03 min"),
        (-5, "0 s"),
        (float("nan"), "0 s"),
        (float("inf"), "0 s"),
    ],
)
def test_format_age_at_every_boundary(seconds, text):
    assert format_age(seconds) == text


def test_data_status_adds_stale_at_120_seconds():
    head = datetime(2026, 12, 4, 13, 45, 3, tzinfo=UTC)

    assert data_status(head, 119.9) == "Live · data to 13:45:03 UTC · last change 1 min 59 s ago"
    assert data_status(head, 120) == "Live · data to 13:45:03 UTC · last change 2 min 00 s ago · stale"
    assert data_status(head, 4) == "Live · data to 13:45:03 UTC · last change 4 s ago"


def test_data_status_starts_with_the_data_bearing_prefix():
    head = datetime(2026, 12, 4, 13, 45, 3, tzinfo=UTC)

    assert data_status(head, 0).startswith("Live · ")
    assert not notices.STOP_DROPPED.startswith(("Replay ", "Live · ", "Live ended "))


def test_map_notice_is_removed():
    # The name is built from parts, so that no file holds the removed name (the pinned grep of this step).
    assert not hasattr(notices, "MAP_" + "NOTICE")


def test_data_status_names_the_session():
    head = datetime(2026, 12, 5, 13, 47, 47, tzinfo=UTC)

    assert data_status(head, 4, "Qualifying") == "Live · data to 13:47:47 UTC · last change 4 s ago · Qualifying"
    assert (
        data_status(head, 120, "Practice 3")
        == "Live · data to 13:47:47 UTC · last change 2 min 00 s ago · Practice 3 · stale"
    )
    assert data_status(head, 119.9, "Qualifying").endswith("1 min 59 s ago · Qualifying")


def test_data_status_survives_a_head_at_the_date_limit():
    head = datetime(9999, 12, 31, 23, tzinfo=timezone(timedelta(hours=-5)))

    text = data_status(head, 1.0)

    assert text == "Live · data to --:--:-- UTC · last change 1 s ago"


def test_the_status_name_is_cut_by_display_cells():
    head = datetime(2026, 12, 4, 13, 45, 3, tzinfo=UTC)
    narrow = data_status(head, 4, "N" * 64)
    wide = data_status(head, 4, "\uff2e" * 64)

    assert narrow.endswith(" · " + "N" * 20 + "\u2026")
    assert wide.endswith(" · " + "\uff2e" * 10 + "\u2026")
    assert data_status(head, 4, "N" * 21).endswith(" · " + "N" * 21)
    assert data_status(head, 4, "\uff2e" * 10).endswith(" · " + "\uff2e" * 10)
    assert data_status(head, 120, "N" * 64).endswith(" · " + "N" * 12 + "\u2026 · stale")
    assert data_status(head, 4, "\u00e9" * 40).endswith(" · " + "\u00e9" * 20 + "\u2026")
    assert data_status(head, 4, "e\u0301" * 40).endswith(" · " + "e\u0301" * 6 + "e\u2026")


def test_a_session_name_with_a_line_break_stays_on_one_line():
    head = datetime(2026, 12, 4, 13, 45, 3, tzinfo=UTC)

    assert data_status(head, 4, "Practice\n2").endswith(" \u00b7 Practice 2")
    assert data_status(head, 4, "X\r\nY").endswith(" \u00b7 X Y")
    assert data_status(head, 4, "A\tB\tC\tD").endswith(" \u00b7 A B C D")
    assert data_status(head, 4, " \n\t ") == data_status(head, 4)


def test_data_status_without_a_name_is_unchanged():
    head = datetime(2026, 12, 4, 13, 45, 3, tzinfo=UTC)

    for name in (None, ""):
        assert data_status(head, 4, name) == "Live · data to 13:45:03 UTC · last change 4 s ago"
        assert data_status(head, 120, name) == "Live · data to 13:45:03 UTC · last change 2 min 00 s ago · stale"
    assert data_status(head, 4) == data_status(head, 4, None)


CELL_NAMES = [
    "\u2764\ufe0f" * 24,
    "\u263a\ufe0f" * 24,
    "\u2714\ufe0f" * 24,
    "#\ufe0f" * 24,
    "\u2630" * 24,
    "\u4dc0" * 23,
    "\U0001f468\u200d\U0001f469\u200d\U0001f467" * 9,
    "\u00e9" * 40,
]
RICH_VERSIONS = ["4.1.0", "latest"]
# Rich reads one character at a time. These ranges hold each code point that a feed name can carry.
CELL_RANGES = [range(0x20, 0x40000), range(0xE0000, 0xE01F0)]


def test_the_cell_count_is_never_below_the_rich_count():
    kept = [
        char
        for chars in CELL_RANGES
        for char in map(chr, chars)
        if not 0xD800 <= ord(char) < 0xE000 and without_control(char) == char
    ]

    for version in RICH_VERSIONS:
        below = [char for char in kept if get_character_cell_size(char, version) > _cells(char)]
        assert below == []


@pytest.mark.parametrize("version", RICH_VERSIONS)
@pytest.mark.parametrize("name", CELL_NAMES, ids=[f"name-{n}" for n in range(len(CELL_NAMES))])
def test_a_cut_name_fits_the_rich_cell_count(name, version):
    head = datetime(2026, 12, 4, 13, 45, 3, tzinfo=UTC)
    prefix = data_status(head, 4) + " \u00b7 "

    part = data_status(head, 4, name).removeprefix(prefix)

    assert cell_len(part, version) <= STATUS_NAME_CELLS
    assert not part.endswith("\u200d\u2026")


HEAD = datetime(2026, 12, 4, 13, 45, 3, tzinfo=UTC)
FORMAT_ENDINGS = ["\u200b", "\u200c", "\u200d", "\u200e", "\u200f", "\u2060", "\u061c", "\ufeff", "\u00ad"]


def _format_characters(text):
    return [char for char in text if unicodedata.category(char) == "Cf"]


@pytest.mark.parametrize("ending", FORMAT_ENDINGS, ids=lambda char: f"U+{ord(char):04X}")
@pytest.mark.parametrize("age", [4, 120])
def test_a_whole_session_name_has_no_format_character(ending, age):
    text = data_status(HEAD, age, "Race" + ending)

    assert _format_characters(text) == []
    assert text.endswith(" \u00b7 Race" if age < 120 else " \u00b7 Race \u00b7 stale")


@pytest.mark.parametrize(("age", "kept"), [(4, "abcdefghijklmnopqrst"), (120, "abcdefghijkl")])
def test_a_cut_session_name_has_no_format_character(age, kept):
    name = "".join(f"{letter}\u200d" for letter in "abcdefghijklmnopqrstuvwxyzABCDEF")
    assert len(name) == 64

    text = data_status(HEAD, age, name)

    assert _format_characters(text) == []
    assert f" \u00b7 {kept}\u2026" in text


def test_a_21_cell_name_with_accents_stays_whole():
    name = "Gran Premio de M\u00e9xico"

    text = data_status(HEAD, 119, name)

    assert cell_len(name) == STATUS_NAME_CELLS
    assert text.endswith(" \u00b7 " + name)
    assert "\u2026" not in text


@pytest.mark.parametrize("version", VERSIONS)
def test_the_cell_count_is_never_below_the_rich_count_in_each_unicode_table(version):
    table = load(version)
    narrow = [chr(code) for low, high in notices._NARROW_RANGES for code in range(low, high + 1)]
    strings = ["\u2764\ufe0f" * 24, "#\ufe0f" * 24, "\U0001f468\u200d\U0001f469\u200d\U0001f467" * 9, "\u00e9" * 40]

    assert [char for char in narrow if cell_len(char, version) != 1] == []
    assert [entry for entry in table.widths if entry[2] > 2] == []
    assert [text for text in strings if cell_len(text, version) > sum(_cells(char) for char in text)] == []


def test_a_character_that_rich_counts_as_one_cell_counts_as_one():
    ascii_and_latin = [*range(0x20, 0x7F), *range(0xC0, 0x250)]

    assert [code for code in ascii_and_latin if _cells(chr(code)) != 1] == []
    assert [_cells(char) for char in ("\u4e2d", "\U0001f600", "\u0301")] == [2, 2, 2]


GRID_AGES = [0, 59, 60, 119, 120, 599, 3_599, 3_600, 359_999, 360_000, 10**9]
GRID_VIEWS = [None, "lead fight", "podium fight", "points fight"]
GRID_NAMES = [
    None,
    "",
    "Race",
    "Gran Premio de M\u00e9xico",
    "N" * 64,
    "\uff2e" * 64,
    "\u00e9" * 64,
    "\U0001f468\u200d\U0001f469\u200d\U0001f467" * 9,
    "A\u200d" * 30,
]


@pytest.mark.parametrize("version", VERSIONS)
def test_the_status_line_is_at_most_80_cells_in_each_state(version):
    states = [(age, view, name) for age in GRID_AGES for view in GRID_VIEWS for name in GRID_NAMES]
    texts = {state: data_status(HEAD, state[0], state[2], state[1]) for state in states}

    assert [state for state, text in texts.items() if cell_len(text, version) > 80] == []
    assert [state for state, text in texts.items() if "\n" in text or "\r" in text] == []


def test_the_widest_fields_fill_the_row_exactly():
    widest = data_status(HEAD, 3_599, None, "points fight")

    assert len(widest) == cell_len(widest) == 80
    assert widest.endswith(" \u00b7 stale \u00b7 points fight")
    assert "view:" not in widest
    assert cell_len(data_status(HEAD, 119)) == 56


@pytest.mark.parametrize("name", ["N" * 64, "\uff2e" * 64, "Gran Premio de M\u00e9xico", "\u00e9" * 64])
@pytest.mark.parametrize("age", [120, 3_599, 3_600])
@pytest.mark.parametrize("view", [None, "lead fight", "points fight"])
def test_stale_and_the_view_keep_their_text_when_the_name_is_long(name, age, view):
    text = data_status(HEAD, age, name, view)

    assert " \u00b7 stale" in text
    assert text.endswith(" \u00b7 stale" if view is None else view)
    assert view is None or text.count(view) == 1


def test_a_name_with_less_than_two_cells_of_room_is_left_out():
    text = data_status(HEAD, 3_599, "Race", "lead fight")

    assert text == data_status(HEAD, 3_599, None, "lead fight")
    assert "Race" not in text
    assert " \u00b7  \u00b7 " not in text
    assert text.endswith(" \u00b7 stale \u00b7 lead fight")


def test_format_age_shows_over_99_h_for_a_huge_age():
    assert format_age(359_999) == "99 h 59 min"
    assert format_age(360_000) == "over 99 h"
    assert format_age(10**9) == "over 99 h"
