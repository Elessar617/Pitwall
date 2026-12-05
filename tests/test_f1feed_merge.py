"""Merge feed changes into one state for each topic, with copy on write and bounds on growth."""

import copy
from typing import Any

import pytest

from pitwall.f1feed import merge
from pitwall.f1feed.errors import FeedProtocolError, FeedTooLargeError
from pitwall.f1feed.limits import MAX_DEPTH, MAX_DICT_KEYS, MAX_LIST_ITEMS, MAX_STATE_NODES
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
    sectors: list[Any] = [7, {"t": 1}]
    deep: list[Any] = [1]
    new_items: list[Any] = [{"a": [1]}]
    change = {"Lines": {"1": {"Sectors": sectors, "Extra": {"deep": deep}}}, "New": new_items}
    replacing: list[Any] = [{"x": [1]}, 2]
    after = apply_change(start, "TimingData", change)
    replaced = apply_change(after, "LapCount", {"Laps": replacing})
    whole = apply_change(replaced, "LapCount", replacing)
    frozen = copy.deepcopy([start, after, replaced, whole])

    # The caller changes every mutable part of the inputs after the merge.
    snapshot["TimingData"]["Lines"]["1"]["Sectors"].append(99)
    snapshot["LapCount"]["Laps"].append(99)
    sectors.append(99)
    sectors[1]["t"] = 99
    deep.append(99)
    new_items[0]["a"].append(99)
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
    # SPEC 25 criterion 6 changes this test: a `_kf` of True now replaces the topic, and the key stays stored as data.
    replaced = apply_change(state_of(LapCount={"CurrentLap": 1}), "LapCount", {"_kf": True})
    merged = apply_change(state_of(LapCount={"CurrentLap": 1}), "LapCount", {"_kf": 1})

    assert replaced.topics["LapCount"] == {"_kf": True}
    assert merged.topics["LapCount"] == {"CurrentLap": 1, "_kf": 1}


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


def count_nodes(topics):
    """Count the dicts, lists and leaf values of the topics. Keys do not count. The test's own simple walk."""
    total = 0
    stack = list(topics.values())
    while stack:
        item = stack.pop()
        total += 1
        if isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return total


def test_the_node_budget_is_200000():
    assert MAX_STATE_NODES == 200_000


def test_start_state_counts_the_nodes_of_the_snapshot():
    snapshot = {"TimingData": {"Lines": {"1": {"Gap": "+1", "Sectors": [1, 2]}}}, "LapCount": 3, "Heartbeat": {}}

    state = start_state(snapshot, SUBSCRIBED)

    # TimingData: dict, Lines, 1, Gap, Sectors, 2 items = 7. LapCount = 1. Heartbeat = 1.
    assert state.nodes == 9
    assert state.nodes == count_nodes(snapshot)


def test_each_merge_keeps_the_node_count_equal_to_a_recount():
    state = state_of(
        TimingData={"Lines": {"1": {"Gap": "+1", "Sectors": [1, 2]}, "2": 5}},
        RaceControlMessages={"Messages": [{"Message": "a"}]},
        PitLaneTimeCollection={"PitTimes": {"1": {"a": 1}, "6": {"a": 6}}},
    )
    changes = [
        ("TimingData", {"Lines": {"1": {"Gap": "+2", "New": {"x": [1, {"y": 2}]}}}}),
        ("TimingData", {"Lines": {"2": {"now": "a dict"}}}),
        ("TimingData", {"Lines": {"1": {"Sectors": [9]}}}),
        ("TimingData", {"Lines": {"1": 0}}),
        ("RaceControlMessages", {"Messages": {"4": {"Message": "pad"}, "0": {"Flag": "RED"}}}),
        ("RaceControlMessages", {"Messages": {"_kf": True, "2": [1, 2]}}),
        ("PitLaneTimeCollection", {"PitTimes": {"_deleted": ["1", "99"], "7": {"a": 7}}}),
        ("PitLaneTimeCollection", {"PitTimes": {"_deleted": ["6"], "6": {"a": 8, "b": [1]}}}),
        ("LapCount", {"CurrentLap": 1}),
        ("LapCount", 5),
        ("LapCount", [1, [2, 3]]),
        ("CarData.z", {"ignored": 1}),
        ("TimingData", {"Lines": {"1": None}}),
    ]
    assert state.nodes == count_nodes(state.topics)

    for topic, change in changes:
        state = apply_change(state, topic, change)
        assert state.nodes == count_nodes(state.topics), (topic, change)


def test_a_merge_counts_only_the_nodes_that_it_changes_and_never_walks_the_whole_state(monkeypatch):
    wide = {str(number): {"a": [1, 2], "b": {"c": 1}} for number in range(MAX_DICT_KEYS)}
    state = state_of(TimingData={"Lines": wide}, LapCount={"CurrentLap": 1})
    assert state.nodes > 6_000
    counted = []
    real_count = merge._count

    def spy(value):
        result = real_count(value)
        counted.append(result)
        return result

    monkeypatch.setattr(merge, "_count", spy)

    after = apply_change(state, "TimingData", {"Lines": {"5": {"b": {"c": 2}}, "6": {"a": [7]}}})

    assert sum(counted) < 20
    assert after.nodes == state.nodes - 1


def test_change_over_the_node_budget_is_dropped_and_counted():
    filler = {str(number): [0] * 1_000 for number in range(MAX_STATE_NODES // 1_000 - 1)}
    state = state_of(TimingData={"Lines": filler})
    assert MAX_STATE_NODES - 1_000 < state.nodes < MAX_STATE_NODES - 600

    fits = apply_change(state, "LapCount", {"a": list(range(500))})
    over = apply_change(state, "LapCount", {"a": list(range(3_000))})

    assert fits.dropped == 0
    assert fits.nodes == state.nodes + 502
    assert over.topics == state.topics
    assert over.dropped == 1
    assert over.nodes == state.nodes
    assert "LapCount" not in over.topics


def test_snapshot_over_the_node_budget_raises_too_large():
    at_budget = {"Wide": [0] * (MAX_STATE_NODES - 1)}
    start_state(at_budget, SUBSCRIBED)

    with pytest.raises(FeedTooLargeError):
        start_state({"Wide": [0] * MAX_STATE_NODES}, SUBSCRIBED)


def test_node_count_stays_at_the_budget_under_the_security_probe():
    state = state_of(TimingData={"Lines": {}})

    for number in range(300):
        # 30 new keys, each a dict of 30 leaves: 930 nodes. The 30 parent dicts stay far under MAX_DICT_KEYS.
        keys = {f"n{number}_{outer}": {f"b{inner}": inner for inner in range(30)} for outer in range(30)}
        state = apply_change(state, "TimingData", {"Wide": {f"w{number % 30}": keys}})
        assert state.nodes <= MAX_STATE_NODES

    assert state.dropped > 0
    assert state.nodes == count_nodes(state.topics)
    assert state.nodes > MAX_STATE_NODES - 1_000


def test_a_key_frame_change_replaces_the_topic():
    state = state_of(
        TimingData={"Lines": {"1": {"Position": "3"}, "2": {"Position": "4"}}, "NoEntries": [1, 2], "Withheld": False},
        LapCount={"CurrentLap": 4},
    )
    change = {"Lines": {}, "Withheld": True, "_kf": True}
    before = copy.deepcopy(state)

    after = apply_change(state, "TimingData", change)

    assert after.topics["TimingData"] == {"Lines": {}, "Withheld": True, "_kf": True}
    assert after.topics["TimingData"] is not change
    assert after.topics["LapCount"] == {"CurrentLap": 4}
    assert state == before
    assert change == {"Lines": {}, "Withheld": True, "_kf": True}


def test_a_key_frame_change_fills_a_topic_that_the_state_does_not_hold_yet():
    state = state_of(LapCount={"CurrentLap": 4})

    after = apply_change(state, "TimingData", {"Lines": {"1": {"Position": "1"}}, "_kf": True})

    assert after.topics["TimingData"] == {"Lines": {"1": {"Position": "1"}}, "_kf": True}
    assert after.nodes == count_nodes(after.topics)


@pytest.mark.parametrize("marker", [False, "true", 1, None], ids=["False", "text", "one", "None"])
def test_only_true_key_frame_replaces_the_topic(marker):
    state = state_of(TimingData={"Lines": {"1": {"Position": "3"}}, "Withheld": False})

    after = apply_change(state, "TimingData", {"Lines": {"2": {"Position": "4"}}, "_kf": marker})

    assert after.topics["TimingData"] == {
        "Lines": {"1": {"Position": "3"}, "2": {"Position": "4"}},
        "Withheld": False,
        "_kf": marker,
    }


def test_a_key_frame_inside_a_nested_dict_is_data_and_not_a_marker():
    state = state_of(TimingData={"Lines": {"1": {"Position": "3"}}, "Withheld": False})

    after = apply_change(state, "TimingData", {"Lines": {"_kf": True, "2": {"Position": "4"}}})

    assert after.topics["TimingData"] == {
        "Lines": {"1": {"Position": "3"}, "_kf": True, "2": {"Position": "4"}},
        "Withheld": False,
    }


def test_a_key_frame_in_a_list_change_is_ignored_and_does_not_replace_the_list():
    state = state_of(RaceControlMessages={"Messages": [{"Message": "a"}, {"Message": "b"}], "Other": 1})

    after = apply_change(state, "RaceControlMessages", {"Messages": {"_kf": True, "2": {"Message": "c"}}})

    assert after.topics["RaceControlMessages"] == {
        "Messages": [{"Message": "a"}, {"Message": "b"}, {"Message": "c"}],
        "Other": 1,
    }


def test_a_key_frame_replace_keeps_the_node_count_exact():
    state = state_of(
        TimingData={"Lines": {"1": {"Gap": "+1", "Sectors": [1, 2]}, "2": 5}, "NoEntries": [1, 2, 3]},
        RaceControlMessages={"Messages": [{"Message": "a"}]},
    )
    changes = [
        ("TimingData", {"Lines": {}, "_kf": True}),
        ("TimingData", {"Lines": {"7": {"Gap": "+3", "Sectors": [[1], [2]]}}}),
        ("TimingData", {"Lines": {"9": [1, 2, 3]}, "_kf": True}),
        ("RaceControlMessages", {"Messages": [], "_kf": True}),
        ("PitLaneTimeCollection", {"PitTimes": {"1": {"a": 1}}, "_kf": True}),
        ("CarData.z", {"ignored": 1, "_kf": True}),
    ]

    for topic, change in changes:
        state = apply_change(state, topic, change)
        assert state.nodes == count_nodes(state.topics), (topic, change)
        assert start_state(state.topics, SUBSCRIBED).nodes == state.nodes


def test_a_key_frame_change_over_the_node_cap_is_dropped_whole():
    filler = {str(number): [0] * 1_000 for number in range(MAX_STATE_NODES // 1_000 - 1)}
    state = state_of(TimingData={"Lines": filler}, LapCount={"CurrentLap": 1})

    over = apply_change(state, "LapCount", {"a": list(range(3_000)), "_kf": True})

    assert over.topics == state.topics
    assert over.topics["LapCount"] == {"CurrentLap": 1}
    assert over.dropped == state.dropped + 1
    assert over.nodes == state.nodes


def test_a_key_frame_replace_frees_the_nodes_of_the_old_topic_for_the_new_one():
    filler = {str(number): [0] * 1_000 for number in range(MAX_STATE_NODES // 1_000 - 1)}
    state = state_of(TimingData={"Lines": filler})
    change = {"Lines": {str(number): [0] * 1_000 for number in range(MAX_STATE_NODES // 1_000 - 2)}, "_kf": True}

    merged = apply_change(state, "TimingData", change)
    plain = apply_change(state, "TimingData", {**change, "_kf": False})

    assert merged.dropped == state.dropped
    assert len(merged.topics["TimingData"]["Lines"]) == MAX_STATE_NODES // 1_000 - 2
    assert merged.nodes == count_nodes(merged.topics)
    assert plain.dropped == state.dropped
    assert len(plain.topics["TimingData"]["Lines"]) == MAX_STATE_NODES // 1_000 - 1
