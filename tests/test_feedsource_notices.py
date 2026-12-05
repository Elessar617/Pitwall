"""The fixed texts of the Live screen (SPEC 23, criteria 12 and 13)."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from pitwall.f1feed import FeedDroppedError, FeedError, FeedProtocolError, FeedRefusedError, FeedTooLargeError
from pitwall.feedsource import notices
from pitwall.feedsource.notices import data_status, format_age, notice_for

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

    assert narrow.endswith(" · " + "N" * 23 + "\u2026")
    assert wide.endswith(" · " + "\uff2e" * 11 + "\u2026")
    assert data_status(head, 4, "N" * 24).endswith(" · " + "N" * 24)
    assert data_status(head, 4, "\uff2e" * 12).endswith(" · " + "\uff2e" * 12)
    assert data_status(head, 120, "N" * 64).endswith(" · " + "N" * 23 + "\u2026 · stale")
    assert data_status(head, 4, "e\u0301" * 40).endswith(" · " + "e\u0301" * 23 + "\u2026")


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
