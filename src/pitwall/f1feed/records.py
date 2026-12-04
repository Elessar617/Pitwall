"""Parse one feed record into a plain dict with a depth limit and no control characters."""

import json
from typing import Any

from pitwall.f1feed.errors import BAD_JSON, NOT_AN_OBJECT, TOO_DEEP, FeedProtocolError
from pitwall.f1feed.limits import MAX_DEPTH
from pitwall.textsafe import without_control


def _check_depth(value: Any) -> None:
    """Raise FeedProtocolError when a container of the value nests deeper than MAX_DEPTH levels.

    Bound: an explicit stack replaces recursion. Each container is pushed once, so the work is linear in
    the size of the value, and the stack holds at most the containers that the value has.
    """
    stack = [(value, 1)]
    while stack:
        item, level = stack.pop()
        if not isinstance(item, dict | list):
            continue
        if level > MAX_DEPTH:
            raise FeedProtocolError(TOO_DEEP)
        stack.extend((child, level + 1) for child in (item.values() if isinstance(item, dict) else item))


def _clean(value: Any) -> Any:
    """Return a copy of a parsed JSON value without control characters in any key or string.

    Bound: _check_depth limited the nesting to MAX_DEPTH, so the recursion has at most MAX_DEPTH calls.
    """
    if isinstance(value, str):
        return without_control(value)
    if isinstance(value, list):
        return [_clean(item) for item in value]
    if isinstance(value, dict):
        return {without_control(key): _clean(item) for key, item in value.items()}
    return value


# Marks a text that json refused. A raise inside the except block would keep the JSONDecodeError, and that holds the record.
_REFUSED: Any = object()


def parse_record(text: str) -> dict[str, Any]:
    """Parse one record. Raise FeedProtocolError for invalid JSON, a value that is no object, or deep nesting.

    The json module runs first, because its scan is linear. A text that nests deeper than the interpreter
    allows raises RecursionError, and the function maps that error to FeedProtocolError. A parsed value
    that is deeper than MAX_DEPTH is refused before _clean runs.
    """
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        value = _REFUSED
    if value is _REFUSED:
        raise FeedProtocolError(BAD_JSON)
    if not isinstance(value, dict):
        raise FeedProtocolError(NOT_AN_OBJECT)
    _check_depth(value)
    return _clean(value)
