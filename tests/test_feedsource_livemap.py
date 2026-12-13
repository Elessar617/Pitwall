"""The map state of one feed connection (SPEC 24, criteria 14 to 19 and 40, with Amendment 1)."""

import random
import time
from datetime import datetime
from typing import Any

import pytest
from trackmodel_fakes import (
    YAS_LAYOUT,
    GoldenLoader,
    change_event,
    golden,
    golden_track,
    line_change,
    make_state,
    moment,
    synthetic_track,
    valid_track_dict,
)

from pitwall.f1feed import FeedEvent
from pitwall.feedsource import livemap
from pitwall.feedsource.livemap import (
    MAX_CROSSINGS,
    MAX_LAYOUT_LINES,
    MAX_TRACKED_DRIVERS,
    LiveMap,
)
from pitwall.feedsource.notices import MAP_BAD_DATA, MAP_LAYOUT, MAP_NO_CIRCUIT
from pitwall.trackmodel.data import parse_track
from pitwall.trackmodel.estimate import (
    estimate_distance,
)
from pitwall.trackmodel.place import point_at
from pitwall.trackmodel.shipped import TrackProblem

T0 = 1_796_391_000.0
SYNTHETIC_LAYOUT = (2, 2, 2)


def _cross(live: LiveMap, driver: int, line_id: int, seconds: float, state: Any = None) -> None:
    """Observe a crossing of `line_id` at T0 + seconds, with the merged state of a ready Yas Marina session."""
    when = T0 + seconds
    live.observe(change_event("TimingData", line_change(driver, line_id), when, state or make_state()), moment(when))


def _tick(live: LiveMap, seconds: float, topic: str = "Heartbeat", state: Any = None) -> None:
    when = T0 + seconds
    live.observe(change_event(topic, {"Utc": "x"}, when, state or make_state()), moment(when))


def _ready(loader: GoldenLoader | None = None) -> LiveMap:
    live = LiveMap.open(make_state(), loader or GoldenLoader())
    assert live.text is None
    return live


def test_empty_map_has_no_track_no_text_and_no_marker():
    live = LiveMap.empty()

    assert (live.track, live.text, live.clock, live.key, live.ignored) == (None, None, None, None, 0)
    assert live.markers() == {}
    assert live.distances() == {}
    _tick(live, 5)
    assert (live.clock, live.track, live.text) == (T0 + 5, None, None)


def test_open_with_the_shipped_track_is_ready():
    loader = GoldenLoader()

    live = LiveMap.open(make_state(), loader)

    assert live.track == golden_track()
    assert (live.text, live.key, live.clock, live.ignored) == (None, 70, None, 0)
    assert loader.calls == [70]
    assert (live.tracked_drivers, live.stored_crossings, live.seen_lines) == (0, 0, 0)
    assert live.markers() == {}


@pytest.mark.parametrize("key", [None, True, "70", 70.0, 71, 0, -1, 10**30])
def test_unknown_or_missing_circuit_key_gives_the_no_circuit_text(key):
    loader = GoldenLoader()

    live = LiveMap.open(make_state(key), loader)

    assert (live.track, live.text) == (None, MAP_NO_CIRCUIT)
    assert loader.calls == ([] if not isinstance(key, int) or isinstance(key, bool) else [key])


def test_bad_file_gives_the_bad_data_text():
    wrong_key = parse_track(valid_track_dict() | {"circuit_key": 71})
    for outcome in (TrackProblem("bad_file"), "not a track", None, wrong_key):
        loader = GoldenLoader(k70=outcome)

        live = LiveMap.open(make_state(), loader)

        assert (live.track, live.text) == (None, MAP_BAD_DATA)
        assert loader.calls == [70]


@pytest.mark.parametrize("layout", [(5, 9, 9), (5, 9, 10, 1), (10, 9, 5), (5, 9), ()])
def test_a_layout_that_differs_gives_the_layout_text(layout):
    live = LiveMap.open(make_state(70, layout), GoldenLoader())

    assert (live.track, live.text) == (golden_track(), MAP_LAYOUT)
    assert live.key == 70


def _text_states() -> dict[str, LiveMap]:
    return {
        "no-circuit": LiveMap.open(make_state(71), GoldenLoader()),
        "bad-file": LiveMap.open(make_state(), GoldenLoader(k70=TrackProblem("bad_file"))),
        "layout": LiveMap.open(make_state(70, (5, 9, 9)), GoldenLoader()),
        "no-layout": LiveMap.open(make_state(70, None), GoldenLoader()),
    }


@pytest.mark.parametrize("name", ["no-circuit", "bad-file", "layout", "no-layout"])
def test_a_text_state_has_no_markers_and_stores_no_crossing(name):
    live = _text_states()[name]
    text = live.text

    _cross(live, 1, 3, 10, state=make_state(70, (5, 9, 9)) if name != "no-layout" else make_state(70, None))
    _tick(live, 12)

    assert live.crossings(1) == ()
    assert (live.tracked_drivers, live.stored_crossings, live.seen_lines) == (0, 0, 0)
    assert live.markers() == {}
    assert live.distances() == {}
    assert live.text == text
    assert live.clock == T0 + 12


def test_a_missing_layout_waits_and_becomes_ready_when_the_state_lists_it():
    loader = GoldenLoader()
    live = LiveMap.open(make_state(70, None), loader)
    assert (live.track, live.text) == (golden_track(), MAP_LAYOUT)

    _cross(live, 1, 3, 10, state=make_state(70, None))
    assert live.text == MAP_LAYOUT
    assert live.crossings(1) == ()

    _cross(live, 1, 4, 20, state=make_state())
    assert live.text is None
    assert live.crossings(1) == ((4, T0 + 20),)
    assert loader.calls == [70]


def test_a_layout_that_differs_waits_until_the_state_lists_the_track_layout():
    loader = GoldenLoader()
    live = LiveMap.open(make_state(70, None), loader)

    _cross(live, 1, 3, 10, state=make_state(70, (5, 9, 9)))
    assert (live.text, live.crossings(1)) == (MAP_LAYOUT, ())
    _cross(live, 1, 4, 20, state=make_state(70, (5, 9, 9)))
    assert (live.text, live.crossings(1)) == (MAP_LAYOUT, ())
    _cross(live, 1, 5, 30, state=make_state(70, (5, 9, 10)))

    assert live.text is None
    assert live.crossings(1) == ((5, T0 + 30),)
    assert loader.calls == [70]


def test_a_ready_map_does_not_read_the_layout_again():
    live = _ready()

    _cross(live, 1, 3, 10, state=make_state(70, (5, 9, 9)))
    _cross(live, 1, 4, 20, state=make_state(70, None))

    assert live.text is None
    assert live.crossings(1) == ((3, T0 + 10), (4, T0 + 20))


def _synthetic_live() -> LiveMap:
    loader = GoldenLoader(k99=synthetic_track())
    return LiveMap.open(make_state(99, SYNTHETIC_LAYOUT), loader)


@pytest.mark.parametrize("case", golden()["dedup"], ids=[case["name"] for case in golden()["dedup"]])
def test_dedup_cases_match_the_spike_rule(case):
    live = _synthetic_live()

    for line_id, when in sorted(case["events"], key=lambda event: event[1]):
        state = make_state(99, SYNTHETIC_LAYOUT)
        live.observe(change_event("TimingData", line_change(7, line_id, SYNTHETIC_LAYOUT), when, state), moment(when))

    assert live.crossings(7) == tuple((line, when) for line, when in case["expected"])


def test_a_line_that_the_track_lacks_is_not_stored():
    # The track lists the lines 0, 1 and 3 of the layout (2, 2), and not the line 2.
    loader = GoldenLoader(k70=parse_track(valid_track_dict()))
    live = LiveMap.open(make_state(70, (2, 2)), loader)
    assert live.text is None

    for line_id, seconds in ((2, 10), (3, 20), (2, 30)):
        when = T0 + seconds
        live.observe(
            change_event("TimingData", line_change(4, line_id, (2, 2)), when, make_state(70, (2, 2))), moment(when)
        )

    assert live.crossings(4) == ((3, T0 + 20),)
    assert live.seen_lines == 1


def test_a_crossing_outside_the_sectors_of_the_layout_is_not_stored():
    live = _ready()
    wide = {
        "Lines": {"1": {"Sectors": {"0": {"Segments": {"5": {"Status": 1}}}, "3": {"Segments": {"0": {"Status": 1}}}}}}
    }

    live.observe(change_event("TimingData", wide, T0 + 5, make_state()), moment(T0 + 5))

    assert (live.crossings(1), live.tracked_drivers) == ((), 0)


def test_a_crossing_older_than_the_last_of_the_driver_is_ignored():
    live = _ready()
    _cross(live, 1, 0, 100)

    _cross(live, 1, 1, 90)
    assert (live.crossings(1), live.ignored) == (((0, T0 + 100),), 1)
    _cross(live, 2, 1, 90)
    assert (live.crossings(2), live.ignored) == (((1, T0 + 90),), 1)
    _cross(live, 1, 1, 100)
    assert live.crossings(1) == ((0, T0 + 100), (1, T0 + 100))
    assert live.ignored == 1
    # An ignored crossing does not renew the repeat clock of its line.
    _cross(live, 1, 0, 104)
    assert live.crossings(1) == ((0, T0 + 100), (1, T0 + 100))


def test_a_fresh_crossing_gives_a_marker_at_once():
    live = _ready()
    _cross(live, 10, 5, 0)

    assert 10 in live.distances()
    assert live.markers().keys() == {10}


@pytest.mark.parametrize("driver", ["10", "1", "6"])
def test_streaming_distances_equal_the_golden_values(driver):
    section = golden()["drivers"][driver]
    state = make_state()
    wrong = []

    for known, offset, at, wanted, mode in section["queries"]:
        live = LiveMap.open(state, GoldenLoader())
        for line_id, when in section["crossings"][:known]:
            live.observe(change_event("TimingData", line_change(int(driver), line_id), when, state), moment(when))
        last = section["crossings"][known - 1][1]
        if at > last:
            live.observe(change_event("Heartbeat", {}, at, state), moment(at))
        got = live.distances().get(int(driver))
        same = got is None if wanted is None else got is not None and abs(got - wanted) <= 0.001
        if not same:
            wrong.append((known, offset, mode, wanted, got))

    assert wrong == []


def test_markers_place_each_distance_on_the_outline():
    live = _ready()
    _cross(live, 1, 5, 0)
    _cross(live, 3, 9, 0)
    _tick(live, 2)

    distances = live.distances()
    markers = live.markers()

    assert sorted(markers) == sorted(distances) == [1, 3]
    for driver, distance in distances.items():
        point = point_at(golden_track(), distance)
        assert (markers[driver].x, markers[driver].y) == (point.x, point.y)


def test_a_driver_keeps_at_most_8_crossings():
    live = _ready()

    for index in range(30):
        _cross(live, 1, index % 24, index * 10)

    kept = live.crossings(1)
    assert len(kept) == MAX_CROSSINGS == 8
    assert kept == tuple((index % 24, T0 + index * 10) for index in range(22, 30))
    assert live.stored_crossings == 8


def test_the_map_follows_at_most_64_drivers():
    live = _ready()

    for driver in range(1, 201):
        _cross(live, driver, driver % 24, 10)

    assert live.tracked_drivers == MAX_TRACKED_DRIVERS == 64
    assert all(live.crossings(driver) for driver in range(1, 65))
    assert all(live.crossings(driver) == () for driver in range(65, 201))
    assert live.ignored == 136
    _cross(live, 1, 5, 20)
    assert len(live.crossings(1)) == 2


def test_state_stays_inside_the_caps_over_a_long_hostile_run():
    live = _ready()
    rng = random.Random(24)  # noqa: S311 - a seeded generator makes a repeatable hostile run and guards no secret
    stamps = [0.0, 1.0, 1.0, 5.0, 3.0, 5.0, 9.0, 100.0]
    state = make_state()

    for _ in range(20_000):
        sector, segment = rng.randrange(10), rng.randrange(200)
        change = {
            "Lines": {
                str(rng.randrange(1, 1000)): {"Sectors": {str(sector): {"Segments": {str(segment): {"Status": 1}}}}}
            }
        }
        when = T0 + rng.choice(stamps)
        live.observe(change_event("TimingData", change, when, state), moment(when))

    assert live.tracked_drivers <= MAX_TRACKED_DRIVERS
    assert live.stored_crossings <= MAX_TRACKED_DRIVERS * MAX_CROSSINGS == 512
    assert live.seen_lines <= MAX_TRACKED_DRIVERS * MAX_LAYOUT_LINES
    assert live.seen_lines <= MAX_TRACKED_DRIVERS * len(golden_track().lines)


def test_the_clock_is_the_latest_change_stamp_and_never_moves_back():
    live = _ready()
    assert live.clock is None

    _tick(live, 100)
    assert live.clock == T0 + 100
    _tick(live, 50)
    assert live.clock == T0 + 100
    _cross(live, 1, 0, 40)
    assert live.clock == T0 + 100
    _tick(live, 100.5)
    assert live.clock == T0 + 100.5


FAR_STAMP = 4_070_908_800.0  # 2099-01-01T00:00:00Z


def test_one_far_stamp_moves_the_clock_by_at_most_the_cap():
    live = _ready()
    _tick(live, 0)

    live.observe(change_event("Heartbeat", {"Utc": "x"}, FAR_STAMP, make_state()), moment(FAR_STAMP))

    assert live.clock is not None
    assert T0 < live.clock <= T0 + 150.0


def test_a_far_first_stamp_holds_the_clock_until_the_map_opens_again():
    live = _ready()
    live.observe(change_event("Heartbeat", {"Utc": "x"}, FAR_STAMP, make_state()), moment(FAR_STAMP))

    for second in range(1000):
        _tick(live, second)
    held = live.clock
    reopened = _ready()
    _tick(reopened, 5)

    assert held == FAR_STAMP
    assert _ready().clock is None
    assert reopened.clock == T0 + 5


def test_a_seeded_map_limits_the_first_stamp_to_the_step_cap():
    seed = moment(T0)
    live = LiveMap.open(make_state(), GoldenLoader(), seed)
    assert live.clock == T0

    live.observe(change_event("Heartbeat", {"Utc": "x"}, FAR_STAMP, make_state()), moment(FAR_STAMP))

    assert live.clock == T0 + 150.0


def test_a_seeded_map_follows_a_near_first_stamp_exactly():
    live = LiveMap.open(make_state(), GoldenLoader(), moment(T0))

    _tick(live, 7)

    assert live.clock == T0 + 7


def test_the_clock_recovers_within_the_cap_after_a_far_stamp():
    live = _ready()
    _tick(live, 0)
    live.observe(change_event("Heartbeat", {"Utc": "x"}, FAR_STAMP, make_state()), moment(FAR_STAMP))

    _tick(live, 200)

    assert live.clock == T0 + 200


def test_crossings_are_stored_at_the_capped_clock():
    live = _ready()
    _tick(live, 0)

    live.observe(change_event("TimingData", line_change(1, 5), FAR_STAMP, make_state()), moment(FAR_STAMP))

    assert live.crossings(1) == ((5, T0 + 150.0),)


def test_the_layout_readers_pass_their_limits_to_as_items(monkeypatch):
    sizes = []
    real = livemap.as_items

    def spy(value, *limit):
        result = real(value, *limit)
        sizes.append(len(result))
        return result

    monkeypatch.setattr(livemap, "as_items", spy)
    far = {"Sectors": {"1999": {"Segments": {"1999": {"Status": 2048}}}}}

    livemap.layout_of({"Lines": {"1": far}})
    livemap.crossings_of({"Lines": {"1": far}})

    assert sizes
    assert max(sizes) <= 129


def test_a_heartbeat_change_ages_out_a_marker_at_120_s():
    live = _ready()
    _cross(live, 1, 5, 0)

    _tick(live, 120.0)
    assert 1 in live.distances()
    _tick(live, 120.001)
    assert 1 not in live.distances()
    assert live.markers() == {}


def test_a_change_of_the_wall_clock_changes_no_result(monkeypatch):
    def run() -> tuple[dict[int, float], float | None]:
        live = _ready()
        _cross(live, 1, 5, 0)
        _cross(live, 1, 6, 4)
        _tick(live, 7)
        return live.distances(), live.clock

    first = run()
    monkeypatch.setattr(time, "time", lambda: 0.0)
    monkeypatch.setattr(time, "monotonic", lambda: 10**9)
    assert run() == first


def test_observe_ignores_a_snapshot_event_and_rejects_a_naive_time():
    live = _ready()
    snapshot = FeedEvent("snapshot", 1, None, None, None, make_state())

    live.observe(snapshot, moment(T0))
    assert live.clock is None
    with pytest.raises(ValueError, match="aware"):
        live.observe(change_event("Heartbeat", {}, T0, make_state()), datetime(2026, 12, 4))


HOSTILE_CHANGES = [
    None,
    [],
    "x",
    5,
    2.5,
    True,
    {},
    {"Lines": None},
    {"Lines": []},
    {"Lines": {"1": 5}},
    {"Lines": {"1": {"Sectors": 3}}},
]


@pytest.mark.parametrize("topic", ["TimingData", "SessionInfo", "Heartbeat", None])
@pytest.mark.parametrize("change", HOSTILE_CHANGES, ids=[repr(c) for c in HOSTILE_CHANGES])
def test_observe_handles_any_change_value(topic, change):
    for live in (_ready(), *_text_states().values(), LiveMap.empty()):
        live.observe(change_event(topic or "x", change, T0 + 1, make_state()), moment(T0 + 1))
        live.observe(FeedEvent("change", 1, topic, change, moment(T0 + 2), make_state()), moment(T0 + 2))

        assert live.clock == T0 + 2


def test_a_new_circuit_key_without_data_clears_the_map():
    loader = GoldenLoader()
    live = _ready(loader)
    _cross(live, 1, 5, 0)
    assert live.markers()
    live.ignored = 3

    live.observe(change_event("SessionInfo", {"Meeting": {}}, T0 + 10, make_state(71)), moment(T0 + 10))

    assert (live.key, live.track, live.text) == (71, None, MAP_NO_CIRCUIT)
    assert live.markers() == {}
    assert live.crossings(1) == ()
    assert (live.tracked_drivers, live.stored_crossings, live.seen_lines) == (0, 0, 0)
    assert (live.clock, live.ignored) == (T0 + 10, 3)
    _cross(live, 1, 6, 20)
    assert live.crossings(1) == ()
    assert loader.calls == [70, 71]


def test_a_new_circuit_key_with_data_opens_after_its_layout():
    loader = GoldenLoader()
    live = LiveMap.open(make_state(71), loader)
    assert (live.track, live.text) == (None, MAP_NO_CIRCUIT)

    live.observe(change_event("SessionInfo", {}, T0 + 5, make_state(70, (5, 9, 9))), moment(T0 + 5))
    assert (live.key, live.track, live.text) == (70, golden_track(), MAP_LAYOUT)
    _cross(live, 1, 5, 10, state=make_state(70, (5, 9, 9)))
    assert (live.text, live.crossings(1)) == (MAP_LAYOUT, ())
    _cross(live, 1, 5, 15, state=make_state())
    assert live.text is None
    _cross(live, 2, 7, 20)
    _tick(live, 22)

    assert sorted(live.markers()) == [1, 2]
    assert loader.calls == [71, 70]


def test_a_session_info_change_with_the_same_key_keeps_the_crossings():
    loader = GoldenLoader()
    live = _ready(loader)
    _cross(live, 1, 5, 0)

    live.observe(change_event("SessionInfo", {"Name": "x"}, T0 + 3, make_state(70, None)), moment(T0 + 3))

    assert live.crossings(1) == ((5, T0),)
    assert (live.text, live.key) == (None, 70)
    assert loader.calls == [70]
    text_state = LiveMap.open(make_state(None), loader)
    text_state.observe(change_event("SessionInfo", {}, T0 + 3, make_state(None)), moment(T0 + 3))
    assert (text_state.text, text_state.key, loader.calls) == (MAP_NO_CIRCUIT, None, [70])


def test_the_loader_is_called_one_time_for_each_new_key():
    loader = GoldenLoader()
    live = _ready(loader)

    for step, key in enumerate([71, 71, 72, None, None, 70, 70, True, 70]):
        when = T0 + step
        live.observe(change_event("SessionInfo", {}, when, make_state(key)), moment(when))

    # 71, 72 and 70 are new keys. None and True leave the key at None. 70 after True is new again.
    assert loader.calls == [70, 71, 72, 70, 70]
    assert live.key == 70


def test_the_estimates_use_the_golden_estimator():
    live = _ready()
    _cross(live, 1, 5, 0)
    _cross(live, 1, 6, 6)
    _tick(live, 9)

    expected = estimate_distance(golden_track(), [(5, T0), (6, T0 + 6)], T0 + 9)
    assert live.distances() == {1: expected}
    assert golden_track().layout == YAS_LAYOUT
