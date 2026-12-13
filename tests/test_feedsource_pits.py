"""The pit events of the feed: one event for each stop, a base line that only real stops raise, and the book of a restart."""

import asyncio
from datetime import datetime

import pytest
from f1feed_fakes import Conn, WaitFor, snapshot_record, sse
from feed_live_fakes import make_rig, state_of, take

from pitwall.f1feed import FeedEvent
from pitwall.f1feed.merge import apply_change
from pitwall.feedsource import mapping
from pitwall.feedsource.mapping import (
    MAX_PIT_EVENTS,
    MAX_PIT_EVENTS_PER_CHANGE,
    DriverRow,
    MapBook,
    book_from_state,
    change_events,
    session_kind,
)

STAMP = datetime.fromisoformat("2026-12-04T13:46:00+00:00")


def _change(state, lines):
    """Return the TimingData change event of `lines` and the merged state after it."""
    change = {"Lines": lines}
    merged = apply_change(state, "TimingData", change)
    return FeedEvent("change", 1, "TimingData", change, STAMP, merged)


def _pit_events(events):
    return [event for event in events if event.kind == "pit"]


def _cars(count, pits):
    """Return a state and a book of `count` cars that all show `pits` stops."""
    lines = {str(number): {"NumberOfLaps": 5, "NumberOfPitStops": pits} for number in range(1, count + 1)}
    state = state_of(TimingData={"Lines": lines})
    return state, book_from_state(state)


def test_a_stop_that_the_budget_held_back_comes_with_the_next_change():
    state, book = _cars(99, 0)
    names_all = {str(number): {"NumberOfPitStops": 1} for number in range(1, 100)}
    event = _change(state, names_all)

    first_book, first = change_events(book, event)
    held = [number for number, row in first_book.rows.items() if row.pits == 0]
    second_book, second = change_events(first_book, _change(event.state, names_all))

    assert len(_pit_events(first)) == MAX_PIT_EVENTS_PER_CHANGE == 64
    assert len(held) == 35
    assert len(_pit_events(second)) == 35
    assert {row.pits for row in second_book.rows.values()} == {1}
    assert len(_pit_events(first)) + len(_pit_events(second)) == 99


def test_a_jump_of_more_than_the_pit_cap_gives_no_event_and_keeps_the_base_line():
    state, book = _cars(1, 0)
    jump = _change(state, {"1": {"NumberOfPitStops": 999}})

    jumped_book, jumped = change_events(book, jump)
    next_book, next_events = change_events(jumped_book, _change(jump.state, {"1": {"NumberOfPitStops": 1}}))

    assert _pit_events(jumped) == []
    assert jumped_book.rows[1].pits == 0
    assert len(_pit_events(next_events)) == 1
    assert next_book.rows[1].pits == 1
    assert MAX_PIT_EVENTS == 8


def test_a_car_with_no_row_that_shows_a_jump_gives_no_event_and_keeps_no_count():
    state = state_of(TimingData={"Lines": {"5": {"Position": "3"}}})
    event = _change(state, {"5": {"NumberOfPitStops": 999}})

    book, events = change_events(MapBook({}, {}), event)

    assert _pit_events(events) == []
    assert book.rows[5].pits is None


@pytest.mark.parametrize(
    ("old", "new", "budget", "expected"),
    [
        (None, 1, 64, 1),
        (0, 8, 64, 8),
        (0, 9, 64, 0),
        (2, 999, 64, 0),
        (3, 3, 64, 0),
        (3, 1, 64, 0),
        (0, None, 64, 0),
        (0, 5, 2, 2),
        (0, 5, 0, 0),
        (0, 5, -3, 0),
    ],
)
def test_pit_stops_counts_the_rise_up_to_the_cap_and_the_budget(old, new, budget, expected):
    assert mapping.pit_stops(old, new, budget) == expected


def test_a_snapshot_of_the_same_session_keeps_the_highest_pit_count():
    previous = MapBook({5: DriverRow(3, None, None, None, 7, 2), 6: DriverRow(None, None, None, None, None, None)}, {})
    lower = state_of(TimingData={"Lines": {"5": {"NumberOfPitStops": 1}, "6": {"NumberOfPitStops": 1}, "7": {}}})

    book = book_from_state(lower, previous)

    assert book.rows[5].pits == 2
    assert book.rows[6].pits == 1
    assert book.rows[7].pits is None
    assert book_from_state(lower).rows[5].pits == 1


async def test_the_row_kind_follows_the_folded_session_type():
    result = {"Heartbeat": {"Utc": "x"}, "SessionInfo": {"Key": 100, "Type": " Race "}, "TimingData": {"Lines": {}}}
    rig = make_rig(Conn(script=[sse({}), sse(snapshot_record(result)), WaitFor(asyncio.Event())]))

    await take(rig.source, 1)

    assert rig.source.session_type == "Race"
    assert session_kind(state_of(SessionInfo={"Type": " Race "})) == "race"
    assert session_kind(state_of(SessionInfo={"Type": "\x00" * 200 + "Race"})) == "race"
    assert session_kind(state_of(SessionInfo={"Type": "Racer"})) == "practice"
    assert session_kind(state_of(SessionInfo={})) == "practice"
