"""Map the merged feed state to the models of the tower (SPEC 23, criteria 4 to 10)."""

import copy
from datetime import UTC, datetime

import pytest
from feed_live_fakes import fixture_snapshot_state, race_state, state_of

from pitwall.f1feed import FeedEvent, FeedState
from pitwall.f1feed.merge import apply_change
from pitwall.feedsource.mapping import (
    MAX_PIT_EVENTS,
    DriverRow,
    MapBook,
    as_items,
    book_from_state,
    change_events,
    driver_row,
    driver_rows,
    drivers_from_state,
    session_key_of,
    session_kind,
    snapshot_events,
    stints_from_state,
)
from pitwall.openf1.replay import KIND_PRIORITY
from pitwall.screens.live_timing import fold_events

HAM_STINTS = [(1, "MEDIUM", 1, 4, 0), (2, "MEDIUM", 5, 7, 4), (3, "SOFT", 8, 13, 0), (4, "SOFT", 14, 14, 6)]
NOR_STINTS = [(1, "MEDIUM", 1, 7, 0), (2, "SOFT", 8, 10, 0), (3, "SOFT", 11, 16, 3)]


def _pins(stints, number):
    return [
        (s.stint_number, s.compound, s.lap_start, s.lap_end, s.tyre_age_at_start)
        for s in stints
        if s.driver_number == number
    ]


def _by_number(drivers):
    return {d.driver_number: d for d in drivers}


def test_drivers_from_the_fixture_snapshot_match_the_pins():
    result = drivers_from_state(fixture_snapshot_state())

    drivers = _by_number(result.items)
    assert len(result.items) == 22
    assert result.skipped == 0
    nor, ham = drivers[1], drivers[44]
    assert (nor.name_acronym, nor.full_name, nor.team_name, nor.team_colour) == (
        "NOR",
        "Lando NORRIS",
        "McLaren",
        "F47600",
    )
    assert (ham.name_acronym, ham.team_colour) == ("HAM", "ED1131")


def test_drivers_skip_bad_entries_and_count_them():
    good = {"Tla": "AAA", "FullName": "A A", "TeamName": "T", "TeamColour": "112233"}
    state = state_of(
        DriverList={
            "7": good,
            "_kf": True,
            "8": None,
            "9": {**good, "Tla": ""},
            "10": {**good, "FullName": 5},
            "11": {**good, "TeamName": None},
            "1234": good,
            "٣": good,
            "0": good,
            "x": good,
            "12": {**good, "TeamColour": 7},
        }
    )

    result = drivers_from_state(state)

    assert sorted(_by_number(result.items)) == [7, 12]
    assert _by_number(result.items)[12].team_colour is None
    assert result.skipped == 8


def test_driver_keys_with_a_leading_zero_are_skipped():
    def driver(tla):
        return {"Tla": tla, "FullName": f"{tla} X", "TeamName": "T", "TeamColour": "112233"}

    def stints(compound):
        return {"Stints": [{"Compound": compound, "TotalLaps": 3, "StartLaps": 0}]}

    def line(position):
        return {"Position": position, "NumberOfLaps": 4, "NumberOfPitStops": 1}

    state = state_of(
        DriverList={"7": driver("AAA"), "007": driver("BBB")},
        TimingAppData={"Lines": {"7": stints("SOFT"), "007": stints("HARD")}},
        TimingData={"Lines": {"7": line("1"), "007": line("2")}},
    )
    event = FeedEvent(
        "change", 1, "TimingData", {"Lines": {"007": {"Position": "5"}}}, datetime(2026, 12, 4, tzinfo=UTC), state
    )

    drivers, stints_, rows = drivers_from_state(state), stints_from_state(state), driver_rows(state)
    _, events = change_events(book_from_state(state), event)

    assert [(d.driver_number, d.name_acronym) for d in drivers.items] == [(7, "AAA")]
    assert drivers.skipped == 1
    assert _pins(stints_.items, 7) == [(1, "SOFT", 1, 3, 0)]
    assert stints_.skipped == 1
    assert {number: row.position for number, row in rows.items()} == {7: 1}
    assert events == []


def test_drivers_of_a_missing_or_wrong_topic_are_empty():
    assert drivers_from_state(state_of()).items == ()
    assert drivers_from_state(state_of(DriverList=[1, 2])).items == ()
    assert drivers_from_state(FeedState({}, frozenset())).skipped == 0


def test_stints_from_the_fixture_snapshot_match_the_pins():
    result = stints_from_state(fixture_snapshot_state())

    assert _pins(result.items, 1) == NOR_STINTS
    assert _pins(result.items, 44) == HAM_STINTS
    assert result.skipped == 0


def test_stints_read_a_dict_with_digit_keys_and_skip_none_items():
    first = {"Compound": "SOFT", "TotalLaps": 3, "StartLaps": 0}
    second = {"Compound": "HARD", "TotalLaps": 5, "StartLaps": 0}
    as_dict = state_of(TimingAppData={"Lines": {"5": {"Stints": {"0": first, "2": second}}}})
    as_list = state_of(TimingAppData={"Lines": {"5": {"Stints": [first, None, second, "text", 7]}}})

    from_dict = stints_from_state(as_dict)
    from_list = stints_from_state(as_list)

    assert _pins(from_dict.items, 5) == [(1, "SOFT", 1, 3, 0), (3, "HARD", 4, 8, 0)]
    assert _pins(from_list.items, 5) == [(1, "SOFT", 1, 3, 0), (3, "HARD", 4, 8, 0)]
    assert from_dict.skipped == 1
    assert from_list.skipped == 3


def test_stint_with_missing_lap_counts_has_one_lap():
    state = state_of(
        TimingAppData={
            "Lines": {
                "5": {
                    "Stints": [
                        {"Compound": "SOFT"},
                        {"Compound": "HARD", "TotalLaps": 3, "StartLaps": 5},
                        {"Compound": "", "TotalLaps": True, "StartLaps": "x"},
                    ]
                }
            }
        }
    )

    result = stints_from_state(state)

    assert _pins(result.items, 5) == [(1, "SOFT", 1, 1, None), (2, "HARD", 2, 2, 5), (3, None, 3, 3, None)]


def test_stints_of_a_race_state_start_at_lap_one():
    assert _pins(stints_from_state(race_state()).items, 63) == [(1, "SOFT", 1, 11, 0)]


def hostile_state() -> FeedState:
    """Return a state with the hostile values of criterion 9."""
    good = {"Tla": "AAA", "FullName": "A A", "TeamName": "T", "TeamColour": "112233"}
    big = int("9" * 400)
    return state_of(
        DriverList={
            "1": {**good, "Tla": "[bold red]X[/]", "FullName": "Na\x1b[2Jme\ud800"},
            "٣": good,
            "2": None,
            "3": {**good, "TeamName": "\x00\x01"},
            "4": {**good, "TeamColour": True},
        },
        TimingAppData={
            "Lines": {
                "1": {
                    "Stints": [
                        None,
                        {"Compound": "SO\x1bFT", "TotalLaps": True, "StartLaps": big},
                        {"Compound": "HARD", "TotalLaps": big, "StartLaps": -5},
                        {"Compound": "HARD", "TotalLaps": "inf", "StartLaps": float("inf")},
                    ]
                },
                "2": {"Stints": {"0": {"Compound": "SOFT"}, "٣": {"Compound": "X"}, "_kf": True}},
                "٣": {"Stints": [{"Compound": "SOFT"}]},
                "3": None,
                "4": {"Stints": "text"},
            }
        },
        TimingData={
            "Lines": {
                "1": {
                    "Position": True,
                    "NumberOfLaps": big,
                    "LastLapTime": {"Value": "\ud800"},
                    "TimeDiffToFastest": "inf",
                },
                "٣": {"Position": "1"},
                "2": None,
                "3": {"Position": "3", "TimeDiffToFastest": "x" * 400, "TimeDiffToPositionAhead": "+1\x1b[0m LAP"},
                "4": {"Position": "2", "NumberOfLaps": 5, "LastLapTime": {"Value": "1:29.510"}},
            }
        },
        RaceControlMessages={"Messages": {"0": {"Utc": big, "Message": "[red]X\x1b[0m"}, "_kf": True, "٣": {}}},
    )


def test_hostile_state_maps_without_an_exception():
    state = hostile_state()

    drivers = drivers_from_state(state)
    stints = stints_from_state(state)

    assert [d.driver_number for d in drivers.items] == [1, 4]
    first = drivers.items[0]
    assert (first.name_acronym, first.full_name) == ("[bold red]X[/]", "Na[2Jme")
    assert first.team_colour == "112233"
    assert drivers.items[1].team_colour is None
    assert drivers.skipped >= 3
    for stint in stints.items:
        assert 1 <= stint.lap_start <= stint.lap_end <= 5_000
        assert stint.compound is None or stint.compound.isprintable()
        assert stint.tyre_age_at_start is None or 0 <= stint.tyre_age_at_start <= 999
    assert stints.skipped >= 2
    events = snapshot_events(state, datetime(2026, 12, 4, 13, 50, tzinfo=UTC))
    assert sorted(driver_rows(state)) == [1, 3, 4]
    for event in events:
        payload = event.payload
        if event.kind == "position":
            assert 1 <= payload.position <= 99
        if event.kind == "interval":
            assert payload.interval in (None, "+1[0m LAP") or isinstance(payload.interval, float)
            assert payload.gap_to_leader is None
        if event.kind == "race_control":
            assert payload.message == "[red]X[0m"
    assert [e.kind for e in events if e.kind == "race_control"] == ["race_control"]


def test_mapping_caps_the_driver_count():
    good = {"Tla": "AAA", "FullName": "A A", "TeamName": "T"}
    state = state_of(DriverList={str(number): good for number in range(1, 5_001)})

    result = drivers_from_state(state)

    assert len(result.items) == 999
    assert {d.driver_number for d in result.items} == set(range(1, 1_000))
    assert result.skipped == 5_000 - 999


def _event(state, topic, change, stamp="2026-12-04T13:46:00+00:00"):
    merged = apply_change(state, topic, change)
    return FeedEvent("change", 1, topic, change, datetime.fromisoformat(stamp), merged)


def _line(state, number):
    return state.topics["TimingData"]["Lines"][str(number)]


def _kinds(events):
    return [(e.kind, e.payload.driver_number) for e in events]


def test_practice_row_pins_from_the_fixture():
    state = fixture_snapshot_state()

    rows = {number: driver_row(_line(state, number), "practice") for number in (1, 3, 63, 18)}

    assert rows[1] == DriverRow(position=1, interval=None, gap=None, last_lap=89.51, laps=17, pits=2)
    assert (rows[3].position, rows[3].interval, rows[3].gap) == (2, 0.141, 0.141)
    assert (rows[63].position, rows[63].interval, rows[63].gap) == (3, 0.451, 0.592)
    assert (rows[63].last_lap, rows[63].laps, rows[63].pits) == (385.327, 18, 4)
    assert rows[18].position == 22
    assert sorted(driver_rows(state)) == sorted(int(key) for key in state.topics["TimingData"]["Lines"])


def test_race_row_reads_interval_and_gap_to_leader():
    state = race_state()

    row = driver_row(_line(state, 63), "race")
    leader = driver_row(_line(state, 1), "race")

    assert (row.position, row.interval, row.gap, row.laps, row.pits) == (3, 12.1, "1 LAP", 11, 2)
    assert (leader.interval, leader.gap) == (None, None)
    assert session_kind(state) == "race"
    assert session_kind(fixture_snapshot_state()) == "practice"
    assert session_kind(state_of()) == "practice"
    assert session_kind(state_of(SessionInfo={"Type": "Qualifying"})) == "practice"
    assert session_kind(state_of(SessionInfo=["Race"])) == "practice"


def test_row_fields_of_the_wrong_type_become_none():
    line = {
        "Position": 1,
        "NumberOfLaps": True,
        "NumberOfPitStops": "2",
        "LastLapTime": "1:29.510",
        "TimeDiffToFastest": 3,
        "TimeDiffToPositionAhead": ["+1"],
    }

    assert driver_row(line, "practice") == DriverRow(None, None, None, None, None, None)
    assert driver_row(None, "race") == DriverRow(None, None, None, None, None, None)
    assert driver_row({"NumberOfLaps": 10**400, "NumberOfPitStops": -1}, "race").laps is None
    assert driver_row({"NumberOfLaps": 10**400, "NumberOfPitStops": -1}, "race").pits is None
    assert driver_row({"IntervalToPositionAhead": "+1.0"}, "race").interval is None


def test_snapshot_events_of_the_fixture_hold_the_pinned_tower():
    state = fixture_snapshot_state()
    ts = datetime(2026, 12, 4, 13, 50, tzinfo=UTC)

    positions, intervals, last_laps, current_laps = fold_events(snapshot_events(state, ts))

    assert len(positions) == 22
    assert (positions[1], positions[3], positions[63], positions[18]) == (1, 2, 3, 22)
    assert intervals[3] == (0.141, 0.141)
    assert intervals[63] == (0.451, 0.592)
    assert 1 not in intervals
    assert last_laps[1] == 89.51
    assert last_laps[63] == 385.327
    assert (current_laps[1], current_laps[44]) == (18, 16)
    assert {e.kind for e in snapshot_events(state, ts)} == {
        "position",
        "interval",
        "lap_completed",
        "lap_started",
        "race_control",
    }


def test_snapshot_events_are_sorted_like_the_replay_engine():
    state = fixture_snapshot_state()
    ts = datetime(2026, 12, 4, 13, 50, tzinfo=UTC)

    events = snapshot_events(state, ts)

    keys = [(e.ts, KIND_PRIORITY[e.kind], getattr(e.payload, "driver_number", None) or -1) for e in events]
    assert keys == sorted(keys)
    assert not any(e.kind == "pit" for e in events)


def test_snapshot_race_control_messages_become_events():
    state = fixture_snapshot_state()
    ts = datetime(2026, 12, 4, 13, 50, tzinfo=UTC)

    events = [e for e in snapshot_events(state, ts) if e.kind == "race_control"]

    assert len(events) == 59
    assert events[0].ts == datetime(2026, 12, 4, 12, 46, 10, tzinfo=UTC)
    assert events[0].payload.message == "RISK OF RAIN FOR F1 FREE PRACTICE 2 IS 0%"
    assert events[2].payload.flag == "GREEN"
    assert events[-1].ts == datetime(2026, 12, 4, 13, 44, 19, tzinfo=UTC)


def test_snapshot_race_control_skips_bad_items_and_keeps_good_ones():
    ts = datetime(2026, 12, 4, 13, 50, tzinfo=UTC)
    messages = [None, "text", {"Utc": "bad", "Message": "LATE\x1b"}, {"Utc": "2026-12-04T13:00:00"}, {"Message": ""}]
    state = state_of(RaceControlMessages={"Messages": messages})

    events = snapshot_events(state, ts)

    assert [(e.ts, e.payload.message) for e in events] == [(ts, "LATE")]


def test_a_position_change_emits_one_position_event():
    state = fixture_snapshot_state()
    book = book_from_state(state)

    new_book, events = change_events(book, _event(state, "TimingData", {"Lines": {"3": {"Position": "1"}}}))

    assert _kinds(events) == [("position", 3)]
    assert events[0].payload.position == 1
    assert events[0].ts == datetime(2026, 12, 4, 13, 46, tzinfo=UTC)
    assert new_book.rows[3].position == 1
    assert book.rows[3].position == 2


def test_a_gap_change_emits_one_interval_event():
    state = fixture_snapshot_state()
    book = book_from_state(state)
    change = {"Lines": {"63": {"TimeDiffToFastest": "+0.700"}}}

    new_book, events = change_events(book, _event(state, "TimingData", change))

    assert _kinds(events) == [("interval", 63)]
    assert (events[0].payload.interval, events[0].payload.gap_to_leader) == (0.451, 0.7)
    assert new_book.rows[63].gap == 0.7


def test_a_new_lap_time_emits_completed_and_started_events():
    state = fixture_snapshot_state()
    book = book_from_state(state)
    change = {"Lines": {"1": {"LastLapTime": {"Value": "1:28.000"}, "NumberOfLaps": 18}}}

    new_book, events = change_events(book, _event(state, "TimingData", change))

    assert _kinds(events) == [("lap_started", 1), ("lap_completed", 1)]
    assert events[0].payload.lap_number == 19
    assert (events[1].payload.lap_number, events[1].payload.lap_duration) == (18, 88.0)
    assert (new_book.rows[1].laps, new_book.rows[1].last_lap) == (18, 88.0)


def test_a_completed_lap_with_no_count_carries_no_lap_number():
    state = state_of(TimingData={"Lines": {"5": {"Position": "1"}, "6": {"Position": "2", "NumberOfLaps": 9}}})
    book = book_from_state(state)
    change = {"Lines": {"5": {"LastLapTime": {"Value": "1:28.000"}}, "6": {"LastLapTime": {"Value": "1:29.000"}}}}

    _, events = change_events(book, _event(state, "TimingData", change))

    done = {e.payload.driver_number: e.payload for e in events if e.kind == "lap_completed"}
    assert done[5].lap_number is None
    assert done[5].lap_duration == 88.0
    assert done[6].lap_number == 9


def test_a_rising_pit_count_emits_a_pit_event_with_no_duration():
    state = fixture_snapshot_state()
    book = book_from_state(state)
    change = {"Lines": {"1": {"NumberOfPitStops": 3}}}

    _, events = change_events(book, _event(state, "TimingData", change))

    assert _kinds(events) == [("pit", 1)]
    assert (events[0].payload.pit_duration, events[0].payload.lap_number) == (None, 18)
    lower = {"Lines": {"1": {"NumberOfPitStops": 1}}}
    assert change_events(book, _event(state, "TimingData", lower))[1] == []


def test_a_repeated_value_emits_nothing():
    state = fixture_snapshot_state()
    book = book_from_state(state)
    change = {"Lines": {"1": {"Position": "1", "LastLapTime": {"Value": "1:29.510"}}, "3": {"NumberOfLaps": 18}}}

    new_book, events = change_events(book, _event(state, "TimingData", change))

    assert events == []
    assert new_book == book


def test_a_new_race_control_message_is_emitted_once():
    state = fixture_snapshot_state()
    book = book_from_state(state)
    message = {"Utc": "2026-12-04T13:45:28", "Category": "Other", "Message": "CAR 87 DELETED"}
    first = _event(state, "RaceControlMessages", {"Messages": {"59": message}})

    book2, events = change_events(book, first)
    book3, again = change_events(book2, _event(first.state, "RaceControlMessages", {"Messages": {"59": message}}))

    assert [(e.kind, e.payload.message) for e in events] == [("race_control", "CAR 87 DELETED")]
    assert events[0].ts == datetime(2026, 12, 4, 13, 45, 28, tzinfo=UTC)
    assert again == []
    assert book3 == book2


def test_other_topics_emit_no_replay_event():
    state = fixture_snapshot_state()
    book = book_from_state(state)

    for topic, change in (
        ("Heartbeat", {"Utc": "2026-12-04T13:45:18Z"}),
        ("TimingAppData", {"Lines": {"1": {"Stints": {"3": {"TotalLaps": 12}}}}}),
        ("TimingStats", {"Lines": {"1": {"Line": 1}}}),
        ("WeatherData", {"AirTemp": "20"}),
    ):
        new_book, events = change_events(book, _event(state, topic, change))
        assert events == []
        assert new_book == book


def test_hostile_timing_changes_never_raise():
    state = fixture_snapshot_state()
    book = book_from_state(state)

    for change in ({"Lines": None}, {"Lines": []}, {"Lines": {"٣": {}, "x": 1, "1": None}}, {"_kf": True}, "text"):
        _, events = change_events(book, _event(state, "TimingData", change))
        assert isinstance(events, list)
    bad = {"Lines": {"1": {"Position": True, "NumberOfLaps": 10**400, "LastLapTime": {"Value": "\ud800"}}}}
    new_book, events = change_events(book, _event(state, "TimingData", bad))
    assert new_book.rows[1].position is None
    assert all(e.kind != "lap_completed" for e in events)


def test_mapping_does_not_change_the_event_or_the_state():
    state = fixture_snapshot_state()
    event = _event(state, "TimingData", {"Lines": {"1": {"Position": "2", "NumberOfLaps": 18}}})
    before = copy.deepcopy((event, state))

    snapshot_events(state, datetime(2026, 12, 4, 13, 50, tzinfo=UTC))
    book_from_state(state)
    change_events(book_from_state(state), event)
    drivers_from_state(state)
    stints_from_state(state)

    assert (event, state) == before


def test_the_key_frame_marker_is_no_timing_app_line():
    line = {"Stints": [{"Compound": "SOFT", "TotalLaps": 2, "StartLaps": 0}]}
    state = state_of(TimingAppData={"Lines": {"_kf": True, "5": line}})

    result = stints_from_state(state)

    assert _pins(result.items, 5) == [(1, "SOFT", 1, 2, 0)]
    assert result.skipped == 0


def test_change_events_ignores_an_event_that_is_no_change():
    state = fixture_snapshot_state()
    book = book_from_state(state)
    snapshot = FeedEvent("snapshot", 1, None, {}, None, state)
    untimed = FeedEvent("change", 1, "TimingData", {"Lines": {"1": {"Position": "2"}}}, None, state)

    assert change_events(book, snapshot) == (book, [])
    assert change_events(book, untimed) == (book, [])


@pytest.mark.parametrize(
    ("topic", "expected"),
    [
        ({"Key": 11432}, 11432),
        ({"Key": 1}, 1),
        ({"Key": 10**9}, 10**9),
        (None, None),
        ("Qualifying", None),
        ([{"Key": 11432}], None),
        ({}, None),
        ({"Key": None}, None),
        ({"Key": True}, None),
        ({"Key": "11432"}, None),
        ({"Key": 11432.0}, None),
        ({"Key": 0}, None),
        ({"Key": -1}, None),
        ({"Key": 10**9 + 1}, None),
    ],
    ids=lambda value: repr(value)[:30],
)
def test_session_key_of_reads_an_int_key_only(topic, expected):
    state = state_of(Heartbeat={"Utc": "x"}) if topic is None else state_of(SessionInfo=topic)

    assert session_key_of(state) == expected


KEY_FRAME = {"NoEntries": [0, 0, 0], "SessionPart": 0, "Lines": {}, "Withheld": False, "_kf": True}


def test_a_timing_key_frame_keeps_the_book_rows():
    state = fixture_snapshot_state()
    book = book_from_state(state)
    assert len(book.rows) == 22

    reset = _event(state, "TimingData", KEY_FRAME)
    book1, events1 = change_events(book, reset)
    add_one = _event(reset.state, "TimingData", {"Lines": {"1": {"Position": "2"}}})
    book2, events2 = change_events(book1, add_one)
    again = _event(add_one.state, "TimingData", {"Lines": {"1": {"Position": "2"}}})
    book3, events3 = change_events(book2, again)

    assert reset.state.topics["TimingData"]["_kf"] is True
    assert (book1.rows, events1) == (book.rows, [])
    assert book1.messages == book.messages
    assert _kinds(events2) == [("position", 1)]
    assert len(book2.rows) == 22
    assert book2.rows[1].pits == book.rows[1].pits == 2
    assert (book3, events3) == (book2, [])


def test_a_key_frame_with_the_same_pit_count_emits_no_pit_event():
    state = fixture_snapshot_state()
    book = book_from_state(state)
    frame = _event(state, "TimingData", {**copy.deepcopy(dict(state.topics["TimingData"])), "_kf": True})

    new_book, events = change_events(book, frame)

    assert sum(row.pits or 0 for row in book.rows.values()) > 0
    assert events == []
    assert new_book.rows == book.rows


def test_a_key_frame_that_the_merge_dropped_keeps_the_book():
    state = state_of(TimingData={"Lines": {"5": {"Position": "3", "NumberOfLaps": 7, "NumberOfPitStops": 1}}})
    book = book_from_state(state)
    dropped = FeedEvent(
        "change", 1, "TimingData", {"Lines": {}, "_kf": True}, datetime(2026, 12, 4, 13, 46, tzinfo=UTC), state
    )

    new_book, events = change_events(book, dropped)

    assert len(book.rows) == 1
    assert len(new_book.rows) == 1
    assert events == []


def test_a_pit_count_that_reads_none_and_returns_emits_no_pit_event():
    state = state_of(TimingData={"Lines": {"5": {"Position": "3", "NumberOfLaps": 7}}})
    book = _pit_book(2)
    lost = _event(state, "TimingData", {"Lines": {"5": {"NumberOfPitStops": None}}})
    back = _event(lost.state, "TimingData", {"Lines": {"5": {"NumberOfPitStops": 2}}})

    book1, events1 = change_events(book, lost)
    book2, events2 = change_events(book1, back)

    assert [e for e in events1 + events2 if e.kind == "pit"] == []
    assert book1.rows[5].pits == book2.rows[5].pits == 2


def test_one_change_emits_at_most_64_pit_events():
    lines = {str(number): {"Position": str(number), "NumberOfLaps": 7} for number in range(1, 400)}
    state = state_of(TimingData={"Lines": lines})
    book = book_from_state(state)
    stops = {"Lines": {str(number): {"NumberOfPitStops": 1} for number in range(1, 400)}}

    new_book, events = change_events(book, _event(state, "TimingData", stops))

    assert len([e for e in events if e.kind == "pit"]) == 64
    assert len(new_book.rows) == 399
    snapshot = state_of(TimingData={"Lines": {k: {**v, "NumberOfPitStops": 1} for k, v in lines.items()}})
    assert [e for e in snapshot_events(snapshot, datetime(2026, 12, 4, 13, 50, tzinfo=UTC)) if e.kind == "pit"] == []


def test_a_message_at_a_reused_index_with_a_new_text_emits_one_event():
    state = fixture_snapshot_state()
    book = book_from_state(state)
    change = {"Messages": {"0": {"Message": "A NEW TEXT AT INDEX 0"}}}
    first = _event(state, "RaceControlMessages", change)

    book1, events = change_events(book, first)
    book2, again = change_events(book1, _event(first.state, "RaceControlMessages", change))

    assert [(e.kind, e.payload.message) for e in events] == [("race_control", "A NEW TEXT AT INDEX 0")]
    assert (book2, again) == (book1, [])


def test_a_race_control_key_frame_emits_the_message_at_a_reused_index():
    state = fixture_snapshot_state()
    book = book_from_state(state)
    assert 0 in book.messages
    message = {"Utc": "2026-12-05T14:00:00", "Category": "Flag", "Message": "GREEN LIGHT - PIT EXIT OPEN"}
    frame = _event(state, "RaceControlMessages", {"Messages": [message], "_kf": True})

    book1, events = change_events(book, frame)
    later = _event(frame.state, "RaceControlMessages", {"Messages": {"1": {**message, "Message": "NEXT"}}})
    book2, events2 = change_events(book1, later)

    assert [(e.kind, e.payload.message) for e in events] == [("race_control", "GREEN LIGHT - PIT EXIT OPEN")]
    assert set(book1.messages) == {0}
    assert book1.rows == book.rows
    assert [e.payload.message for e in events2] == ["NEXT"]
    assert set(book2.messages) == {0, 1}


@pytest.mark.parametrize("marker", [False, "true", 1, None], ids=["False", "text", "one", "None"])
def test_a_change_without_a_key_frame_keeps_the_book(marker):
    state = fixture_snapshot_state()
    book = book_from_state(state)
    timing = _event(state, "TimingData", {"Lines": {"1": {"Position": "2"}}, "_kf": marker})
    old_message = dict(as_items(state.topics["RaceControlMessages"]["Messages"])[0])
    control = _event(state, "RaceControlMessages", {"Messages": {"0": old_message}, "_kf": marker})

    timing_book, timing_events = change_events(book, timing)
    control_book, control_events = change_events(book, control)

    assert len(timing_book.rows) == 22
    assert _kinds(timing_events) == [("position", 1)]
    assert control_book == book
    assert control_events == []


def _pit_book(pits):
    """Return a book with one row for car 5 that holds the pit count `pits`, or no row for `None`."""
    return MapBook({}, {}) if pits == "no row" else MapBook({5: DriverRow(3, None, None, None, 7, pits)}, {})


def _pit_events(old, new):
    state = state_of(TimingData={"Lines": {"5": {"Position": "3", "NumberOfLaps": 7}}})
    event = _event(state, "TimingData", {"Lines": {"5": {"NumberOfPitStops": new}}})
    book, events = change_events(_pit_book(old), event)
    return book, [e for e in events if e.kind == "pit"], event


@pytest.mark.parametrize("old", ["no row", None], ids=["no row", "row with no count"])
def test_a_pit_count_that_the_book_has_not_seen_counts_from_zero(old):
    book, pits, event = _pit_events(old, 1)

    assert [(e.kind, e.payload.driver_number, e.ts) for e in pits] == [("pit", 5, event.timestamp)]
    assert (pits[0].payload.lap_number, pits[0].payload.pit_duration) == (8, None)
    assert book.rows[5].pits == 1


# The stored count after a jump of more than MAX_PIT_EVENTS: the old count, and None for a car with no count.
JUMP_BASE_LINE = {("no row", 20): None, (None, 20): None, (0, 20): 0, (2, 999): 2}


@pytest.mark.parametrize(
    ("old", "new", "events"),
    [
        ("no row", 1, 1),
        ("no row", 2, 2),
        ("no row", 20, 0),
        (None, 2, 2),
        (None, 20, 0),
        (0, 3, 3),
        (2, 3, 1),
        (2, 4, 2),
        (0, 20, 0),
        (2, 999, 0),
    ],
)
def test_a_rise_of_k_gives_k_events_up_to_the_cap(old, new, events):
    book, pits, _ = _pit_events(old, new)

    assert len(pits) == events
    assert len({e.ts for e in pits}) == min(events, 1)
    # A rise of more than MAX_PIT_EVENTS gives no event, so the base line stays as it was (decision D9).
    assert book.rows[5].pits == (JUMP_BASE_LINE.get((old, new), new))
    assert MAX_PIT_EVENTS == 8


BAD_COUNTS = ["3", True, -1, 1000, 2.5, None]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (2, 2),
        (2, 1),
        (2, 0),
        ("no row", 0),
        (None, 0),
        *((old, bad) for old in (2, "no row", None) for bad in BAD_COUNTS),
    ],
    ids=repr,
)
def test_a_repeat_a_fall_and_a_bad_count_give_no_event(old, new):
    _, pits, _ = _pit_events(old, new)

    assert pits == []


def test_a_snapshot_gives_no_pit_event():
    state = state_of(
        TimingData={"Lines": {"5": {"Position": "3", "NumberOfPitStops": 3}, "7": {"NumberOfPitStops": 1}}}
    )

    events = snapshot_events(state, datetime(2026, 12, 5, 14, 0, tzinfo=UTC))

    assert [e.kind for e in events] == ["position"]
    assert all(e.kind != "pit" for e in snapshot_events(fixture_snapshot_state(), datetime(2026, 12, 5, tzinfo=UTC)))


def test_cell_texts_are_one_line_with_no_format_character():
    entry = {"Tla": "VE\nR", "FullName": "A\u200fB", "TeamName": "T\u200eX", "TeamColour": "ff\n00"}
    stint = {"Compound": "SO\tFT", "TotalLaps": 3, "StartLaps": 0}
    message = {
        "Utc": "2026-12-04T13:00:00",
        "Message": "X\nY\u200d",
        "Category": "Fl\nag",
        "Flag": "GRE\tEN",
        "Scope": "Tr\u200fack\r\nA",
    }
    ts = datetime(2026, 12, 4, 13, 50, tzinfo=UTC)

    driver = _by_number(drivers_from_state(state_of(DriverList={"7": entry})).items)[7]
    stints = stints_from_state(state_of(TimingAppData={"Lines": {"5": {"Stints": [stint]}}})).items
    (event,) = snapshot_events(state_of(RaceControlMessages={"Messages": [message]}), ts)

    assert (driver.name_acronym, driver.full_name, driver.team_name, driver.team_colour) == (
        "VE R",
        "AB",
        "TX",
        "ff 00",
    )
    assert [item.compound for item in stints] == ["SO FT"]
    assert event.payload.message == "X Y"
    assert (event.payload.category, event.payload.flag, event.payload.scope) == ("Fl ag", "GRE EN", "Track A")
