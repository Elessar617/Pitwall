"""Pick the live session from the season schedule (SPEC 23, criterion 11)."""

from datetime import UTC, datetime, timedelta

import pytest
from feed_live_fakes import make_race

from pitwall.feedsource.sessions import SessionChoice, choose_session

RACE_START = datetime(2026, 12, 6, 13, 0, tzinfo=UTC)


def _at(start, seconds):
    return start + timedelta(seconds=seconds)


def test_a_time_inside_a_window_is_open():
    races = [make_race(start=RACE_START, sessions={"fp1": datetime(2026, 12, 4, 9, 30, tzinfo=UTC)})]

    choice = choose_session(races, datetime(2026, 12, 6, 14, 0, tzinfo=UTC))

    assert choice == SessionChoice("open", "Race", "Abu Dhabi Grand Prix", RACE_START)


@pytest.mark.parametrize(
    ("field", "label", "run_s", "trail_s"),
    [
        ("fp1", "Practice 1", 3_600, 3_600),
        ("fp2", "Practice 2", 3_600, 3_600),
        ("fp3", "Practice 3", 3_600, 3_600),
        ("sprint_qualifying", "Sprint Qualifying", 2_700, 3_600),
        ("sprint", "Sprint", 3_600, 3_600),
        ("qualifying", "Qualifying", 3_600, 3_600),
        ("start", "Race", 10_800, 1_800),
    ],
)
def test_window_bounds_are_exact_for_each_session_type(field, label, run_s, trail_s):
    start = datetime(2026, 12, 5, 14, 0, tzinfo=UTC)
    later = datetime(2027, 1, 1, tzinfo=UTC)
    race = make_race(start=start) if field == "start" else make_race(start=later, sessions={field: start})
    lower = _at(start, -900)
    upper = _at(start, run_s + trail_s)

    assert choose_session([race], lower).state == "open"
    assert choose_session([race], lower).label == label
    assert choose_session([race], _at(lower, -1)).state == "upcoming"
    assert choose_session([race], upper).state == "open"
    assert choose_session([race], _at(upper, 1)).state != "open"


def test_a_late_qualifying_is_open_until_7200_seconds_after_start():
    start = datetime(2026, 12, 5, 14, 0, tzinfo=UTC)
    race = make_race(start=datetime(2027, 1, 1, tzinfo=UTC), sessions={"qualifying": start})

    assert choose_session([race], _at(start, 7_200)).state == "open"
    assert choose_session([race], _at(start, 7_201)).state != "open"


def test_a_long_trail_does_not_hide_the_next_session():
    quali = datetime(2026, 12, 5, 14, 0, tzinfo=UTC)
    race = make_race(start=_at(quali, 7_000), sessions={"qualifying": quali})

    trailing = choose_session([race], _at(quali, 6_000))
    overlap = choose_session([race], _at(quali, 6_500))
    after = choose_session([race], _at(quali, 7_201))

    assert (trailing.state, trailing.label) == ("open", "Qualifying")
    assert (overlap.state, overlap.label) == ("open", "Race")
    assert (after.state, after.label) == ("open", "Race")


def test_the_race_window_of_the_race_day_is_pinned():
    races = [make_race(start=RACE_START)]

    assert choose_session(races, datetime(2026, 12, 6, 12, 45, 0, tzinfo=UTC)).state == "open"
    assert choose_session(races, datetime(2026, 12, 6, 16, 30, 0, tzinfo=UTC)).state == "open"
    assert choose_session(races, datetime(2026, 12, 6, 12, 44, 59, tzinfo=UTC)).state == "upcoming"
    assert choose_session(races, datetime(2026, 12, 6, 16, 30, 1, tzinfo=UTC)).state == "none"


def test_the_later_of_two_open_windows_wins():
    first = datetime(2026, 12, 5, 14, 0, tzinfo=UTC)
    second = first + timedelta(minutes=30)
    race = make_race(start=datetime(2026, 12, 6, 13, 0, tzinfo=UTC), sessions={"fp3": first, "qualifying": second})

    choice = choose_session([race], first + timedelta(minutes=40))

    assert (choice.state, choice.label, choice.start) == ("open", "Qualifying", second)


def test_a_time_between_sessions_gives_the_next_session():
    fp1 = datetime(2026, 12, 4, 9, 30, tzinfo=UTC)
    qualifying = datetime(2026, 12, 5, 14, 0, tzinfo=UTC)
    races = [
        make_race(race_name="Late Race", start=datetime(2027, 3, 1, 13, 0, tzinfo=UTC)),
        make_race(start=RACE_START, sessions={"fp1": fp1, "qualifying": qualifying}),
    ]

    choice = choose_session(races, datetime(2026, 12, 4, 20, 0, tzinfo=UTC))

    assert choice == SessionChoice("upcoming", "Qualifying", "Abu Dhabi Grand Prix", qualifying)


def test_a_time_after_the_last_session_gives_none():
    races = [make_race(start=RACE_START)]

    assert choose_session(races, datetime(2026, 12, 7, tzinfo=UTC)) == SessionChoice("none", None, None, None)
    assert choose_session([], datetime(2026, 12, 7, tzinfo=UTC)).state == "none"


def test_sessions_with_no_time_are_skipped():
    race = make_race(start=RACE_START)

    choice = choose_session([race], datetime(2026, 12, 4, tzinfo=UTC))

    assert (choice.state, choice.label, choice.start) == ("upcoming", "Race", RACE_START)
