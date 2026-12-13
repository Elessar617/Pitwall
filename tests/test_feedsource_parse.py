"""Read feed values: lists, gaps, lap times and positions (SPEC 23, criteria 1 to 3)."""

import math

import pytest
from feed_live_fakes import state_of

from pitwall.feedsource import mapping
from pitwall.feedsource.mapping import (
    MAX_LIST_ITEMS,
    as_items,
    drivers_from_state,
    parse_gap,
    parse_lap_time,
    parse_position,
)


def test_as_items_returns_a_list_as_is_with_none_items():
    assert as_items([{"a": 1}, None, 3]) == [{"a": 1}, None, 3]


def test_as_items_builds_no_list_past_the_limit():
    assert len(as_items({"1999": 1}, 10)) <= 10
    assert as_items({"1": "b", "9": "j", "10": "k", "1999": 1}, 10) == [None, "b", *[None] * 7, "j"]
    assert as_items(["a", "b", "c"], 2) == ["a", "b"]


def test_as_items_reads_a_dict_with_digit_keys_in_index_order():
    value = {"2": "c", "0": "a", "4": "e"}

    assert as_items(value) == ["a", None, "c", None, "e"]


@pytest.mark.parametrize(
    "value",
    [{"٣": "x"}, {"_kf": True}, {"-1": "x"}, {"1.5": "x"}, {" 1": "x"}, {}, None, "text", 7, True, 1.5],
)
def test_as_items_ignores_non_ascii_digit_keys_and_other_values(value):
    assert as_items(value) == []


def test_as_items_ignores_a_bad_key_next_to_good_keys():
    assert as_items({"٣": "x", "0": "a", "_kf": True}) == ["a"]


def test_as_items_stops_at_the_item_cap():
    assert MAX_LIST_ITEMS == 2_000
    assert len(as_items(list(range(2_500)))) == MAX_LIST_ITEMS
    assert len(as_items({"1999": "x"})) == MAX_LIST_ITEMS
    assert as_items({"2000": "x"}) == []
    assert as_items({"9" * 400: "x"}) == []


def test_as_items_does_not_change_its_input():
    source = [1, None]
    result = as_items(source)
    result.append(2)

    assert source == [1, None]


@pytest.mark.parametrize(
    ("text", "expected"),
    [("+0.141", 0.141), ("+12.3", 12.3), ("1", 1.0), ("+0.000", 0.0), ("-0.5", -0.5), (" +1.5 ", 1.5)],
)
def test_parse_gap_reads_a_plus_number_as_a_float(text, expected):
    assert parse_gap(text) == expected
    assert isinstance(parse_gap(text), float)


@pytest.mark.parametrize(
    ("text", "expected"),
    [("1 LAP", "1 LAP"), ("+1 LAP", "+1 LAP"), ("LAP", "LAP"), ("a" * 16, "a" * 16), ("1\x00 L\x1bAP", "1 LAP")],
)
def test_parse_gap_keeps_a_short_text(text, expected):
    assert parse_gap(text) == expected


@pytest.mark.parametrize(
    "value",
    ["", None, 5, 1.5, True, [], {}, "nan", "inf", "-inf", "Infinity", "a" * 17, "9" * 400, "\x00\x01", "\ud800"],
)
def test_parse_gap_drops_empty_long_and_non_finite_values(value):
    assert parse_gap(value) is None


def test_parse_gap_refuses_fullwidth_and_combining_text():
    assert parse_gap("\uff0b\uff11\uff12\uff0e\uff13") is None
    assert parse_gap("e\u0301" * 8) is None
    assert parse_gap("+12.345") == 12.345


def test_parse_gap_never_returns_a_non_finite_float():
    for text in ("1e999", "+1e5", "0x10", "1_0"):
        result = parse_gap(text)
        assert result is None or isinstance(result, str) or math.isfinite(result)


@pytest.mark.parametrize(
    ("text", "expected"),
    [("1:29.510", 89.51), ("6:25.327", 385.327), ("59.900", 59.9), ("1:00.000", 60.0), ("0:59.999", 59.999)],
)
def test_parse_lap_time_reads_minutes_and_seconds(text, expected):
    assert parse_lap_time(text) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        None,
        89.5,
        True,
        "abc",
        "1:2:3",
        "1:29",
        "1:29.5555",
        ":29.5",
        "-1:29.510",
        "1:75.000",
        "٣:29.510",
        "24:00:01",
        "1440:01.000",
        "99999:00.000",
    ],
)
def test_parse_lap_time_rejects_bad_shapes(value):
    assert parse_lap_time(value) is None


def test_parse_lap_time_rejects_a_value_over_one_day():
    assert parse_lap_time("1440:00.000") == 86_400.0
    assert parse_lap_time("1440:00.001") is None


@pytest.mark.parametrize(("text", "expected"), [("1", 1), ("22", 22), ("99", 99), ("07", 7)])
def test_parse_position_accepts_one_to_ninety_nine_only(text, expected):
    assert parse_position(text) == expected
    assert type(parse_position(text)) is int


@pytest.mark.parametrize("value", ["0", "100", "٣", "", "1.0", "-1", " 1", True, False, None, 3, 3.0, [], "00"])
def test_parse_position_rejects_everything_else(value):
    assert parse_position(value) is None


def test_a_padded_driver_name_is_kept():
    padded = {
        "Tla": " " * 128 + "VER",
        "FullName": "\x00" * 200 + "Max VERSTAPPEN",
        "TeamName": "\t" * 300 + "Red Bull",
    }

    result = drivers_from_state(state_of(DriverList={"1": padded}))

    # One row went in, so exactly one item out means the row was not dropped.
    (driver,) = result.items
    assert (driver.name_acronym, driver.full_name, driver.team_name) == ("VER", "Max VERSTAPPEN", "Red Bull")


def _spy_on_as_items(monkeypatch):
    """Wrap mapping.as_items. Return the list that holds the (limit, length of the result) of each call."""
    calls = []
    real = mapping.as_items

    def spy(value, limit=MAX_LIST_ITEMS):
        result = real(value, limit)
        calls.append((limit, len(result)))
        return result

    monkeypatch.setattr(mapping, "as_items", spy)
    return calls


def test_the_stint_reader_passes_its_limit_to_as_items(monkeypatch):
    calls = _spy_on_as_items(monkeypatch)
    state = state_of(TimingAppData={"Lines": {"1": {"Stints": {"1999": {"Compound": "SOFT"}}}}})

    result = mapping.stints_from_state(state)

    assert result.items == ()
    assert calls
    assert max(length for _, length in calls) <= mapping.MAX_STINTS
    assert {limit for limit, _ in calls} == {mapping.MAX_STINTS}


def test_the_message_reader_passes_its_limit_to_as_items(monkeypatch):
    calls = _spy_on_as_items(monkeypatch)
    messages = {"1999": {"Utc": "2026-12-04T13:45:03", "Message": "LATE"}, "0": {"Message": "FIRST"}}
    state = state_of(RaceControlMessages={"Messages": messages})

    book = mapping.book_from_state(state)

    assert [text for _, text in book.messages.values()] == ["FIRST"]
    assert calls
    assert max(length for _, length in calls) <= mapping.MAX_MESSAGES
    assert {limit for limit, _ in calls} == {mapping.MAX_MESSAGES}
