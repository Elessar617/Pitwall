"""Map the merged feed state to the models of the tower (SPEC 23, criteria 4 to 10)."""

from feed_live_fakes import fixture_snapshot_state, race_state, state_of

from pitwall.f1feed import FeedState
from pitwall.feedsource.mapping import drivers_from_state, stints_from_state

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


def test_mapping_caps_the_driver_count():
    good = {"Tla": "AAA", "FullName": "A A", "TeamName": "T"}
    state = state_of(DriverList={str(number): good for number in range(1, 5_001)})

    result = drivers_from_state(state)

    assert len(result.items) == 999
    assert {d.driver_number for d in result.items} == set(range(1, 1_000))
    assert result.skipped == 5_000 - 999
