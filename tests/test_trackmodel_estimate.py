"""The V2 estimator against the golden table of the spike code (SPEC 24, criteria 6 to 9)."""

import math

import derive_circuit_lines
import pytest
from trackmodel_fakes import golden, golden_track, synthetic_track

import pitwall.trackmodel.estimate as estimate
from pitwall.feedsource import livemap
from pitwall.trackmodel.estimate import (
    estimate_distance,
)

MAX_ERROR_M = 0.001
DRIVERS = ["10", "1", "6"]
SYNTHETIC = {case["name"]: case for case in golden()["synthetic"]["cases"]}
EXPECTED_NAMES = [
    "empty_history",
    "before_first_crossing",
    "first_crossing_only",
    "stale_at_120_exact",
    "stale_after_120",
    "line_not_in_circuit",
    "next_line_no_reference",
    "pace_line_no_reference",
    "pace_clamped_max",
    "pace_clamped_min",
    "pace_steps_over_3",
    "pace_gap_too_long",
    "walk_one_missed_line",
    "hold_after_two_missed_lines",
    "wrap_over_the_start_line",
]


def _pairs(rows):
    return [(int(line), float(moment)) for line, moment in rows]


@pytest.mark.parametrize("driver", DRIVERS)
def test_v2_matches_the_spike_code_on_the_golden_queries(driver):
    track = golden_track()
    section = golden()["drivers"][driver]
    crossings = _pairs(section["crossings"])
    wrong = []

    for known, offset, at, wanted, mode in section["queries"]:
        got = estimate_distance(track, crossings[:known], at)
        same = got is None if wanted is None else got is not None and abs(got - wanted) <= MAX_ERROR_M
        if not same:
            wrong.append((known, offset, mode, wanted, got))

    assert len(section["queries"]) == 400
    assert len(crossings) == 40
    assert wrong == []


def test_golden_table_covers_every_outcome():
    section = golden()
    rows = [row for driver in section["drivers"].values() for row in driver["queries"]]
    counted = {mode: sum(1 for row in rows if row[4] == mode) for mode in ("run", "walk", "hold", "none")}

    assert list(section["drivers"]) == DRIVERS
    assert len(rows) == 1200
    assert counted == {"run": 396, "walk": 191, "hold": 493, "none": 120}
    assert section["header"]["mode_counts"] == counted
    assert [row[3] is None for row in rows] == [row[4] == "none" for row in rows]
    assert sorted({row[1] for row in rows}) == [0, 1, 2, 4, 8, 16, 32, 64, 120, 121]


def test_constants_equal_the_spike_constants():
    constants = golden()["header"]["constants"]

    assert estimate.STALE_S == constants["STALE_S"] == 120.0
    assert estimate.MAX_MISSED_LINES == constants["MAX_MISSED_LINES"] == 2
    assert estimate.HOLD_FRACTION == constants["HOLD_FRACTION"] == 0.97
    assert estimate.MAX_DURATION_S == constants["MAX_DURATION_S"] == 60.0
    assert estimate.PACE_MIN == constants["PACE_MIN"] == 0.7
    assert estimate.PACE_MAX == constants["PACE_MAX"] == 3.0
    assert estimate.MAX_PACE_LINES == constants["MAX_PACE_LINES"] == 3
    assert livemap.DEDUP_S == constants["DEDUP_S"] == 5.0
    assert derive_circuit_lines.MIN_LINE_SAMPLES == constants["MIN_LINE_SAMPLES"] == 5
    assert derive_circuit_lines.PIT_OFFSET_M == constants["PIT_OFFSET_M"] == 25.0
    assert derive_circuit_lines.MAX_DURATION_S == constants["MAX_DURATION_S"] == 60.0
    assert derive_circuit_lines.DEDUP_S == constants["DEDUP_S"] == 5.0


def test_synthetic_cases_are_the_15_of_the_spec_in_order():
    assert list(SYNTHETIC) == EXPECTED_NAMES
    track = synthetic_track()
    assert (track.layout, track.lap_length_m, len(track.lines)) == ((2, 2, 2), 1000.0, 6)
    assert [line.reference_s is None for line in track.lines] == [False, False, False, False, True, False]


@pytest.mark.parametrize("name", EXPECTED_NAMES)
def test_v2_matches_the_spike_code_on_the_synthetic_cases(name):
    case = SYNTHETIC[name]

    got = estimate_distance(synthetic_track(), _pairs(case["crossings"]), case["at"])

    if case["distance_m"] is None:
        assert got is None
    else:
        assert got is not None
        assert abs(got - case["distance_m"]) <= MAX_ERROR_M


def test_no_estimate_before_the_first_crossing():
    track = synthetic_track()

    assert estimate_distance(track, [], 1000.0) is None
    assert estimate_distance(track, [(0, 100.0)], 99.999) is None
    assert estimate_distance(track, [(0, 100.0)], 100.0) is not None


def test_no_estimate_when_the_last_crossing_is_older_than_120_s():
    track = synthetic_track()

    assert estimate_distance(track, [(0, 100.0)], 220.0) is not None
    assert estimate_distance(track, [(0, 100.0)], 220.001) is None


def test_no_estimate_when_the_next_line_has_no_reference_time():
    track = synthetic_track()

    # Line 4 has no reference time, so a car after line 3 has no walk to line 4.
    assert estimate_distance(track, [(3, 100.0)], 101.0) is None
    # A car that waits for the line after a missed line meets the same gap.
    assert estimate_distance(track, [(2, 100.0)], 111.0) is None
    assert estimate_distance(track, [(4, 100.0)], 101.0) is not None


def test_every_estimate_stays_inside_one_lap():
    track = golden_track()
    queries = [(driver["crossings"], row) for driver in golden()["drivers"].values() for row in driver["queries"]]
    found = []

    for crossings, (known, _, at, _, _) in queries:
        got = estimate_distance(track, _pairs(crossings[:known]), at)
        if got is not None:
            found.append(got)

    assert len(found) == 1080
    assert all(math.isfinite(value) and 0.0 <= value < track.lap_length_m for value in found)


def test_estimate_distance_rejects_a_moment_that_is_not_finite():
    for moment in (math.nan, math.inf, -math.inf):
        with pytest.raises(ValueError, match="moment"):
            estimate_distance(synthetic_track(), [(0, 100.0)], moment)


def test_an_earlier_crossing_of_a_line_that_the_track_lacks_gives_no_pace_scaling():
    track = synthetic_track()

    with_foreign = estimate_distance(track, [(9, 100.0), (1, 101.0)], 102.0)

    assert with_foreign == estimate_distance(track, [(1, 101.0)], 102.0)
    assert with_foreign is not None
