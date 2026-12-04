"""Merge each feed change into one state for each topic. Every merge is copy on write."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from pitwall.f1feed.errors import BAD_DELETED, BAD_INDEX, TOO_DEEP, FeedProtocolError
from pitwall.f1feed.limits import MAX_DEPTH, MAX_DICT_KEYS, MAX_LIST_ITEMS

_DELETED = "_deleted"
# `_kf` is a marker with no data. A change for a stored list ignores it.
_KEY_FRAME = "_kf"
# A decimal index with more digits than this is over MAX_LIST_ITEMS, so the code never builds a huge int.
_MAX_INDEX_DIGITS = 9


@dataclass(frozen=True)
class FeedState:
    """The merged state of the feed.

    The code never changes a dict or a list that a FeedState holds. `dropped` counts each change that a bound refused.
    """

    topics: Mapping[str, Any]
    subscribed: frozenset[str]
    dropped: int = 0


@dataclass
class _Scratch:
    """The count of refused changes inside one call of apply_change. It never outlives the call."""

    dropped: int = 0


def _copy(value: Any) -> Any:
    """Return a copy of a JSON value, so that the state shares no list or dict with the caller.

    Bound: the nesting of a value is at most MAX_DEPTH (parse_record and _too_deep refuse more), so the
    recursion makes at most MAX_DEPTH nested calls.
    """
    if isinstance(value, dict):
        return {key: _copy(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_copy(item) for item in value]
    return value


def start_state(snapshot: Mapping[str, Any], subscribed: Iterable[str]) -> FeedState:
    """Return the state that holds a copy of each topic of the snapshot."""
    return FeedState(topics=_copy(dict(snapshot)), subscribed=frozenset(subscribed))


def _too_deep(value: Any, level: int) -> bool:
    """Return True when a container of the value, placed at the level, passes MAX_DEPTH.

    Bound: the recursion stops at level MAX_DEPTH + 1, so it makes at most MAX_DEPTH + 1 nested calls.
    """
    if not isinstance(value, dict | list):
        return False
    if level > MAX_DEPTH:
        return True
    children = value.values() if isinstance(value, dict) else value
    return any(_too_deep(child, level + 1) for child in children)


def _list_index(key: str) -> int:
    """Return the number of a list index key. Raise FeedProtocolError when the key is not a decimal number."""
    if not (key.isascii() and key.isdecimal()):
        raise FeedProtocolError(BAD_INDEX)
    digits = key.lstrip("0") or "0"
    return int(digits) if len(digits) <= _MAX_INDEX_DIGITS else MAX_LIST_ITEMS


def _merge_list(old: list[Any], change: Mapping[str, Any], level: int, scratch: _Scratch) -> list[Any]:
    """Return a copy of the list with the indexed changes applied in number order. A `_kf` key is ignored.

    Bound: the loop runs once for each key of the change. The list never passes MAX_LIST_ITEMS items.
    """
    merged = list(old)
    for index, key in sorted((_list_index(key), key) for key in change if key != _KEY_FRAME):
        if index >= MAX_LIST_ITEMS:
            scratch.dropped += 1
            continue
        merged.extend([None] * (index + 1 - len(merged)))
        merged[index] = _merge(merged[index], change[key], level + 1, scratch)
    return merged


def _deleted_keys(change: Mapping[str, Any]) -> list[str]:
    """Return the keys that the `_deleted` entry of a change lists. Raise FeedProtocolError for a bad shape."""
    keys = change[_DELETED]
    if not isinstance(keys, list) or not all(isinstance(key, str) for key in keys):
        raise FeedProtocolError(BAD_DELETED)
    return keys


def _merge_dict(old: Mapping[str, Any], change: Mapping[str, Any], level: int, scratch: _Scratch) -> dict[str, Any]:
    """Return a copy of the dict with each `_deleted` key removed first, and then the change merged in.

    The deletes run first, so a change that frees a key at the cap can add a new key.
    Bound: each loop runs once for each key of the change. A new key over MAX_DICT_KEYS keys is dropped.
    """
    merged = dict(old)
    if _DELETED in change:
        for key in _deleted_keys(change):
            merged.pop(key, None)
    for key, value in change.items():
        if key == _DELETED:
            continue
        if key not in merged and len(merged) >= MAX_DICT_KEYS:
            scratch.dropped += 1
            continue
        merged[key] = _merge(merged.get(key), value, level + 1, scratch)
    return merged


def _merge(old: Any, change: Any, level: int, scratch: _Scratch) -> Any:
    """Return the merge of a change into an old value, and leave both arguments as they are.

    A dict change merges into a dict or into a list. Any other change replaces the old value with a copy.
    Bound: each call goes one level deeper, and a container over MAX_DEPTH raises, so the depth stays under 17.
    """
    if not isinstance(change, dict):
        if _too_deep(change, level):
            raise FeedProtocolError(TOO_DEEP)
        return _copy(change)
    if level > MAX_DEPTH:
        raise FeedProtocolError(TOO_DEEP)
    if isinstance(old, list):
        return _merge_list(old, change, level, scratch)
    return _merge_dict(old if isinstance(old, dict) else {}, change, level, scratch)


def apply_change(state: FeedState, topic: str, change: Any) -> FeedState:
    """Return a new state with the change merged into the topic. A topic that the state did not subscribe is dropped.

    Raise FeedProtocolError for a bad list index, a bad `_deleted` entry, or a state deeper than MAX_DEPTH.
    """
    if topic not in state.subscribed:
        return FeedState(state.topics, state.subscribed, state.dropped + 1)
    scratch = _Scratch()
    merged = _merge(state.topics.get(topic, {}), change, 1, scratch)
    return FeedState({**state.topics, topic: merged}, state.subscribed, state.dropped + scratch.dropped)
