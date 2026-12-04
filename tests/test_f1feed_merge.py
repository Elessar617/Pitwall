"""Merge feed changes into one state for each topic, with copy on write and bounds on growth."""

import copy

import pytest

from pitwall.f1feed.errors import FeedProtocolError
from pitwall.f1feed.limits import MAX_DEPTH, MAX_DICT_KEYS, MAX_LIST_ITEMS
from pitwall.f1feed.merge import FeedState, apply_change, start_state

SUBSCRIBED = ("TimingData", "RaceControlMessages", "PitLaneTimeCollection", "LapCount")


def state_of(**topics):
    return start_state(topics, SUBSCRIBED)


def test_start_state_holds_each_snapshot_topic():
    snapshot = {"TimingData": {"Lines": {}}, "Heartbeat": {"Utc": "x"}}

    state = start_state(snapshot, ("TimingData", "Heartbeat", "LapCount"))

    assert state.topics == snapshot
    assert state.subscribed == frozenset({"TimingData", "Heartbeat", "LapCount"})
    assert state.dropped == 0
    assert isinstance(state, FeedState)


def test_apply_change_merges_nested_dicts_and_replaces_scalars():
    state = state_of(TimingData={"Lines": {"1": {"Position": "3", "Gap": "+1", "Sectors": [1, 2]}}, "Withheld": False})

    after = apply_change(
        state, "TimingData", {"Lines": {"1": {"Position": "2", "Sectors": [9]}, "2": {"Position": "4"}}}
    )

    assert after.topics["TimingData"] == {
        "Lines": {"1": {"Position": "2", "Gap": "+1", "Sectors": [9]}, "2": {"Position": "4"}},
        "Withheld": False,
    }


def test_apply_change_does_not_change_its_input_or_earlier_states():
    state = state_of(TimingData={"Lines": {"1": {"Position": "3", "Sectors": [1]}}})
    change = {"Lines": {"1": {"Position": "2"}, "2": {"Position": "4"}}}
    first_copy = copy.deepcopy(state)
    change_copy = copy.deepcopy(change)

    second = apply_change(state, "TimingData", change)
    apply_change(second, "TimingData", {"Lines": {"1": {"Sectors": [5]}}})

    assert state == first_copy
    assert change == change_copy
    assert second.topics["TimingData"]["Lines"]["1"] == {"Position": "2", "Sectors": [1]}


def test_changing_an_event_change_does_not_change_any_state():
    snapshot = {"TimingData": {"Lines": {"1": {"Sectors": [1, 2]}}}, "LapCount": {"Laps": [1]}}
    start = start_state(snapshot, SUBSCRIBED)
    change = {"Lines": {"1": {"Sectors": [7, {"t": 1}], "Extra": {"deep": [1]}}}, "New": [{"a": [1]}]}
    replacing = [{"x": [1]}, 2]
    after = apply_change(start, "TimingData", change)
    replaced = apply_change(after, "LapCount", {"Laps": replacing})
    whole = apply_change(replaced, "LapCount", replacing)
    frozen = copy.deepcopy([start, after, replaced, whole])

    # The caller changes every mutable part of the inputs after the merge.
    snapshot["TimingData"]["Lines"]["1"]["Sectors"].append(99)
    snapshot["LapCount"]["Laps"].append(99)
    change["Lines"]["1"]["Sectors"].append(99)
    change["Lines"]["1"]["Sectors"][1]["t"] = 99
    change["Lines"]["1"]["Extra"]["deep"].append(99)
    change["New"][0]["a"].append(99)
    replacing[0]["x"].append(99)
    replacing.append(99)

    assert [start, after, replaced, whole] == frozen


def test_apply_change_shares_untouched_topics():
    state = state_of(TimingData={"Lines": {}}, LapCount={"CurrentLap": 3})

    after = apply_change(state, "TimingData", {"Lines": {"1": {}}})

    assert after.topics["LapCount"] is state.topics["LapCount"]
    assert after.topics["TimingData"] is not state.topics["TimingData"]


def messages(*texts):
    return state_of(RaceControlMessages={"Messages": [{"Message": text} for text in texts]})


def test_list_index_below_length_merges_into_the_item():
    after = apply_change(messages("a", "b"), "RaceControlMessages", {"Messages": {"0": {"Flag": "RED"}}})

    assert after.topics["RaceControlMessages"]["Messages"] == [{"Message": "a", "Flag": "RED"}, {"Message": "b"}]


def test_list_index_equal_to_length_appends():
    after = apply_change(messages("a", "b"), "RaceControlMessages", {"Messages": {"2": {"Message": "c"}}})

    assert after.topics["RaceControlMessages"]["Messages"] == [{"Message": "a"}, {"Message": "b"}, {"Message": "c"}]


def test_list_index_over_length_pads_with_none():
    after = apply_change(messages("a"), "RaceControlMessages", {"Messages": {"3": {"Message": "d"}}})

    assert after.topics["RaceControlMessages"]["Messages"] == [{"Message": "a"}, None, None, {"Message": "d"}]
    assert after.dropped == 0


def test_list_indices_apply_in_number_order_and_a_padded_item_can_be_filled():
    after = apply_change(messages("a"), "RaceControlMessages", {"Messages": {"10": {"n": 10}, "2": {"n": 2}, "9": 9}})

    items = after.topics["RaceControlMessages"]["Messages"]
    assert len(items) == 11
    assert items[2] == {"n": 2}
    assert items[9] == 9
    assert items[10] == {"n": 10}
    assert items[5] is None


@pytest.mark.parametrize("key", ["x", "-1", "1.5", "", "_deleted", "\uff11", "1 "])
def test_list_index_that_is_not_a_number_raises_protocol_error(key):
    with pytest.raises(FeedProtocolError):
        apply_change(messages("a"), "RaceControlMessages", {"Messages": {key: {"Message": "x"}}})


def test_kf_in_a_list_change_is_ignored():
    state = messages("a", "b")

    only_marker = apply_change(state, "RaceControlMessages", {"Messages": {"_kf": True}})
    with_marker = apply_change(state, "RaceControlMessages", {"Messages": {"_kf": True, "1": {"Flag": "RED"}, "2": 5}})

    assert only_marker.topics == state.topics
    assert only_marker.dropped == 0
    assert with_marker.topics["RaceControlMessages"]["Messages"] == [
        {"Message": "a"},
        {"Message": "b", "Flag": "RED"},
        5,
    ]
    assert with_marker.dropped == 0


def test_kf_in_a_dict_change_stays_a_plain_key():
    after = apply_change(state_of(LapCount={"CurrentLap": 1}), "LapCount", {"_kf": True})

    assert after.topics["LapCount"] == {"CurrentLap": 1, "_kf": True}


def test_deleted_in_a_list_change_still_raises_protocol_error():
    with pytest.raises(FeedProtocolError):
        apply_change(messages("a"), "RaceControlMessages", {"Messages": {"_kf": True, "_deleted": ["0"]}})


def pit_state():
    return state_of(PitLaneTimeCollection={"PitTimes": {"1": {"a": 1}, "6": {"a": 6}, "14": {"a": 14}}})


def test_deleted_removes_the_listed_keys():
    after = apply_change(pit_state(), "PitLaneTimeCollection", {"PitTimes": {"_deleted": ["14", "1"]}})

    assert after.topics["PitLaneTimeCollection"]["PitTimes"] == {"6": {"a": 6}}


def test_deleted_ignores_an_absent_key():
    after = apply_change(pit_state(), "PitLaneTimeCollection", {"PitTimes": {"_deleted": ["99"], "6": {"b": 1}}})

    assert after.topics["PitLaneTimeCollection"]["PitTimes"] == {"1": {"a": 1}, "6": {"a": 6, "b": 1}, "14": {"a": 14}}


@pytest.mark.parametrize("bad", ["14", {"14": 1}, [14], [["14"]], None, 5])
def test_deleted_with_a_bad_shape_raises_protocol_error(bad):
    with pytest.raises(FeedProtocolError):
        apply_change(pit_state(), "PitLaneTimeCollection", {"PitTimes": {"_deleted": bad}})


def test_list_growth_over_the_cap_is_dropped_and_counted():
    after = apply_change(
        messages("a"),
        "RaceControlMessages",
        {"Messages": {str(MAX_LIST_ITEMS): {"m": 1}, "99999999999999999999999": 1}},
    )

    assert len(after.topics["RaceControlMessages"]["Messages"]) == 1
    assert after.dropped == 2
    ok = apply_change(after, "RaceControlMessages", {"Messages": {str(MAX_LIST_ITEMS - 1): {"m": 1}}})
    assert len(ok.topics["RaceControlMessages"]["Messages"]) == MAX_LIST_ITEMS
    assert ok.dropped == 2


def test_dict_keys_over_the_cap_are_dropped_and_counted():
    full = {str(number): number for number in range(MAX_DICT_KEYS)}
    state = state_of(TimingData={"Lines": full})

    after = apply_change(state, "TimingData", {"Lines": {"new": 1, "5": "changed"}})

    assert len(after.topics["TimingData"]["Lines"]) == MAX_DICT_KEYS
    assert "new" not in after.topics["TimingData"]["Lines"]
    assert after.topics["TimingData"]["Lines"]["5"] == "changed"
    assert after.dropped == 1


def test_deleted_runs_before_new_keys_at_the_dict_cap():
    full = {str(number): number for number in range(MAX_DICT_KEYS)}
    state = state_of(TimingData={"Lines": full})

    after = apply_change(state, "TimingData", {"Lines": {"_deleted": ["5"], "new": 1}})

    lines = after.topics["TimingData"]["Lines"]
    assert len(lines) == MAX_DICT_KEYS
    assert lines["new"] == 1
    assert "5" not in lines
    assert after.dropped == 0


def test_a_key_that_a_change_deletes_and_sets_ends_with_the_new_value():
    state = state_of(PitLaneTimeCollection={"PitTimes": {"6": {"a": 6, "old": 1}}})

    after = apply_change(state, "PitLaneTimeCollection", {"PitTimes": {"_deleted": ["6"], "6": {"a": 7}}})

    assert after.topics["PitLaneTimeCollection"]["PitTimes"] == {"6": {"a": 7}}


def nest(levels: int, leaf):
    value = leaf
    for _ in range(levels - 1):
        value = {"a": value}
    return value


def test_merged_depth_over_the_limit_raises_protocol_error():
    state = state_of(TimingData=nest(MAX_DEPTH, {}))

    with pytest.raises(FeedProtocolError):
        apply_change(state, "TimingData", nest(MAX_DEPTH, {"deeper": {"x": 1}}))
    with pytest.raises(FeedProtocolError):
        apply_change(state, "TimingData", {"list": [nest(MAX_DEPTH, {})]})


def test_merged_depth_at_the_limit_is_accepted():
    state = state_of(TimingData={"a": 1})

    after = apply_change(state, "TimingData", {"b": nest(MAX_DEPTH - 1, {})})

    assert after.topics["TimingData"]["b"] is not None


def test_change_for_an_unsubscribed_topic_is_dropped_and_counted():
    state = state_of(TimingData={})

    after = apply_change(state, "CarData.z", {"x": 1})

    assert after.topics == state.topics
    assert after.dropped == 1


def test_change_for_a_subscribed_topic_missing_from_the_snapshot_starts_empty():
    state = state_of(TimingData={})

    after = apply_change(state, "LapCount", {"CurrentLap": 1})

    assert after.topics["LapCount"] == {"CurrentLap": 1}


def test_a_topic_change_that_is_no_dict_replaces_the_topic():
    after = apply_change(state_of(LapCount={"CurrentLap": 1}), "LapCount", 7)

    assert after.topics["LapCount"] == 7


def test_state_size_stays_at_the_cap_over_100000_new_keys():
    state = state_of(TimingData={"Lines": {}})

    for number in range(100_000):
        state = apply_change(state, "TimingData", {"Lines": {f"k{number}": number}})

    assert len(state.topics["TimingData"]["Lines"]) == MAX_DICT_KEYS
    assert state.dropped == 100_000 - MAX_DICT_KEYS
