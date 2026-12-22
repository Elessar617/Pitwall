"""The mini-sector layout and the crossings, read from the feed (SPEC 24, criteria 12 and 13)."""

from typing import Any

import pytest
from feed_live_fakes import fixture_records, fixture_snapshot_state, state_of

from pitwall.feedsource.livemap import (
    MAX_LAYOUT_LINES,
    MAX_READ_DRIVERS,
    MAX_SECTORS,
    circuit_key_of,
    circuit_of,
    crossings_of,
    layout_of,
)
from pitwall.feedsource.mapping import driver_number


def _timing_changes() -> list[dict[str, Any]]:
    return [
        record["arguments"][1]
        for record in fixture_records()
        if record.get("type") == 1 and record["arguments"][0] == "TimingData"
    ]


def _segments(count: int) -> dict[str, Any]:
    return {"Segments": [{"Status": 0} for _ in range(count)]}


def _lines(*bodies: Any) -> dict[str, Any]:
    return {"Lines": {str(number): body for number, body in enumerate(bodies, start=1)}}


def test_layout_of_the_fixture_snapshot_is_5_9_10():
    assert layout_of(fixture_snapshot_state().topics["TimingData"]) == (5, 9, 10)


def test_layout_of_reads_a_dict_with_digit_keys():
    sectors = {"0": {"Segments": {"0": {}, "1": {}}}, "1": {"Segments": {"0": {}}}, "2": {"Segments": [{}, {}, {}]}}

    assert layout_of(_lines({"Sectors": sectors})) == (2, 1, 3)
    assert layout_of(_lines({"Sectors": [_segments(2), _segments(1)]})) == (2, 1)


def test_layout_of_takes_the_first_driver_whose_sectors_all_list_a_segment():
    empty_sector = {"Sectors": [_segments(2), _segments(0)]}
    good = {"Sectors": [_segments(4), _segments(1)]}
    other = {"Sectors": [_segments(9)]}

    assert layout_of(_lines({"Line": 1}, empty_sector, good, other)) == (4, 1)


HOSTILE_TIMING = {
    "none": None,
    "list": [],
    "text": "Lines",
    "no-lines": {},
    "lines-none": {"Lines": None},
    "lines-list": {"Lines": [{"Sectors": [_segments(1)]}]},
    "body-none": _lines(None),
    "body-list": _lines([]),
    "no-sectors": _lines({"Line": 1}),
    "sectors-none": _lines({"Sectors": None}),
    "sectors-empty": _lines({"Sectors": []}),
    "sector-is-none": _lines({"Sectors": [None, None]}),
    "sector-is-a-list": _lines({"Sectors": [[1], [2]]}),
    "sector-has-no-segments": _lines({"Sectors": [{}]}),
    "segments-none": _lines({"Sectors": [{"Segments": None}]}),
    "one-sector-empty": _lines({"Sectors": [_segments(2), _segments(0)]}),
    "9-sectors": _lines({"Sectors": [_segments(1) for _ in range(MAX_SECTORS + 1)]}),
    "total-129": _lines({"Sectors": [_segments(43), _segments(43), _segments(43)]}),
    "one-sector-of-2000": _lines({"Sectors": [_segments(2_000)]}),
    "non-ascii-digit-key": _lines({"Sectors": {"٣": _segments(2)}}),
    "negative-key": _lines({"Sectors": {"-1": _segments(2)}}),
    "gap-in-a-dict": _lines({"Sectors": {"1": _segments(2)}}),
}


@pytest.mark.parametrize("timing", HOSTILE_TIMING.values(), ids=HOSTILE_TIMING.keys())
def test_layout_of_returns_none_for_missing_or_hostile_input(timing):
    assert layout_of(timing) is None


def test_layout_of_accepts_8_sectors_and_a_total_of_128():
    sectors = [_segments(16) for _ in range(MAX_SECTORS)]

    assert layout_of(_lines({"Sectors": sectors})) == (16,) * MAX_SECTORS
    assert sum((16,) * MAX_SECTORS) == MAX_LAYOUT_LINES
    assert layout_of(_lines({"Sectors": [_segments(64), _segments(64)]})) == (64, 64)


def test_layout_of_reads_at_most_the_driver_cap():
    far = {"Lines": {**{f"x{n}": {} for n in range(MAX_READ_DRIVERS)}, "7": {"Sectors": [_segments(2)]}}}
    near = {"Lines": {**{f"x{n}": {} for n in range(MAX_READ_DRIVERS - 1)}, "7": {"Sectors": [_segments(2)]}}}

    assert layout_of(far) is None
    assert layout_of(near) == (2,)


def test_circuit_key_of_reads_an_int_only():
    assert circuit_key_of(fixture_snapshot_state()) == 70
    assert circuit_key_of(state_of()) is None

    def info(**circuit):
        return state_of(SessionInfo={"Meeting": {"Circuit": circuit}})

    assert circuit_key_of(info(Key=71)) == 71
    for bad in (True, False, "70", 70.0, None, [70]):
        assert circuit_key_of(info(Key=bad)) is None
    for bad_info in (None, [], "x", {}, {"Meeting": None}, {"Meeting": {}}, {"Meeting": {"Circuit": []}}):
        assert circuit_key_of(state_of(SessionInfo=bad_info)) is None


def test_circuit_of_reads_the_merged_topic_and_a_change():
    assert circuit_of(fixture_snapshot_state().topics["SessionInfo"]) == {"Key": 70, "ShortName": "Yas Marina Circuit"}
    assert circuit_of({"Meeting": {"Circuit": {"ShortName": "Monza"}}}) == {"ShortName": "Monza"}


NO_CIRCUIT = {
    "none": None,
    "list": [],
    "text": "Meeting",
    "no-meeting": {},
    "meeting-none": {"Meeting": None},
    "meeting-list": {"Meeting": [{"Circuit": {"Key": 70}}]},
    "no-circuit": {"Meeting": {}},
    "circuit-none": {"Meeting": {"Circuit": None}},
    "circuit-text": {"Meeting": {"Circuit": "Monza"}},
}


@pytest.mark.parametrize("info", NO_CIRCUIT.values(), ids=NO_CIRCUIT.keys())
def test_circuit_of_gives_an_empty_dict_for_missing_or_hostile_input(info):
    assert circuit_of(info) == {}


def test_driver_number_is_public_and_keeps_its_rule():
    assert [driver_number(key) for key in ("7", "63", "999", "007", "0", "1000", "٣", "+7", " 7", 7, None)] == [
        7,
        63,
        999,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
    ]


def test_crossings_of_the_fixture_changes_match_the_pins():
    changes = _timing_changes()
    found = [crossing for change in changes for crossing in crossings_of(change)]

    assert len(changes) == 200
    assert len(found) == 164
    assert len({driver for driver, _, _ in found}) == 19
    assert crossings_of(changes[0]) == [(6, 1, 5)]
    assert crossings_of(changes[1]) == [(77, 2, 2)]


def _crossing(driver: object = "7", status: object = 2048, sector: str = "0", segment: str = "0") -> dict[str, Any]:
    return {"Lines": {driver: {"Sectors": {sector: {"Segments": {segment: {"Status": status}}}}}}}


HOSTILE_CHANGES = {
    "none": None,
    "list": [],
    "text": "x",
    "no-lines": {},
    "lines-list": {"Lines": [{}]},
    "key-leading-zero": _crossing(driver="007"),
    "key-zero": _crossing(driver="0"),
    "key-4-digits": _crossing(driver="1000"),
    "key-letters": _crossing(driver="abc"),
    "key-non-ascii": _crossing(driver="٣"),
    "key-signed": _crossing(driver="+7"),
    "key-int": {"Lines": {7: {"Sectors": {"0": {"Segments": {"0": {"Status": 2048}}}}}}},
    "status-true": _crossing(status=True),
    "status-text": _crossing(status="2048"),
    "status-list": _crossing(status=[1]),
    "status-float": _crossing(status=2048.0),
    "status-zero": _crossing(status=0),
    "status-none": _crossing(status=None),
    "body-none": {"Lines": {"7": None}},
    "body-list": {"Lines": {"7": []}},
    "sectors-none": {"Lines": {"7": {"Sectors": None}}},
    "sector-none": {"Lines": {"7": {"Sectors": {"0": None}}}},
    "sector-list": {"Lines": {"7": {"Sectors": {"0": []}}}},
    "segments-none": {"Lines": {"7": {"Sectors": {"0": {"Segments": None}}}}},
    "segment-none": {"Lines": {"7": {"Sectors": {"0": {"Segments": {"0": None}}}}}},
    "segment-int": {"Lines": {"7": {"Sectors": {"0": {"Segments": {"0": 2048}}}}}},
    "sector-key-non-ascii": _crossing(sector="٣"),
    "segment-key-negative": _crossing(segment="-1"),
}


@pytest.mark.parametrize("change", HOSTILE_CHANGES.values(), ids=HOSTILE_CHANGES.keys())
def test_crossings_of_skips_hostile_items(change):
    assert crossings_of(change) == []


def test_crossings_of_reads_a_non_zero_int_status_in_feed_order():
    change = {
        "Lines": {
            "63": {"Sectors": [{"Segments": [{"Status": 0}, {"Status": -1}]}, {"Segments": [{}, {"Status": 2064}]}]},
            "7": {"Sectors": {"2": {"Segments": {"3": {"Status": 2049}}}}},
        }
    }

    assert crossings_of(change) == [(63, 0, 1), (63, 1, 1), (7, 2, 3)]
    assert crossings_of(_crossing(driver="999", status=1)) == [(999, 0, 0)]


def test_crossings_of_reads_at_most_the_read_caps():
    junk = {f"x{n}": {} for n in range(MAX_READ_DRIVERS)}
    far_driver = {"Lines": {**junk, "7": _crossing()["Lines"]["7"]}}
    near_driver = {"Lines": {**{k: junk[k] for k in list(junk)[:-1]}, "7": _crossing()["Lines"]["7"]}}

    assert crossings_of(far_driver) == []
    assert crossings_of(near_driver) == [(7, 0, 0)]
    assert crossings_of(_crossing(sector=str(MAX_SECTORS))) == []
    assert crossings_of(_crossing(sector=str(MAX_SECTORS - 1))) == [(7, MAX_SECTORS - 1, 0)]
    assert crossings_of(_crossing(segment=str(MAX_LAYOUT_LINES))) == []
    assert crossings_of(_crossing(segment=str(MAX_LAYOUT_LINES - 1))) == [(7, 0, MAX_LAYOUT_LINES - 1)]
    sectors_as_list = {"Lines": {"7": {"Sectors": [{} for _ in range(MAX_SECTORS)] + [{"Segments": [{"Status": 1}]}]}}}
    assert crossings_of(sectors_as_list) == []
