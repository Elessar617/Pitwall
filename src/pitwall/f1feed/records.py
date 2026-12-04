"""Parse one feed record into a plain dict with a depth limit and no control characters."""

import json
import re
from typing import Any

from pitwall.f1feed.errors import BAD_JSON, NOT_AN_OBJECT, TOO_DEEP, FeedProtocolError
from pitwall.f1feed.limits import MAX_DEPTH
from pitwall.textsafe import without_control

# A JSON string (with its escapes) or one bracket. The text of a string never counts as a bracket.
_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[\[\]{}]', re.DOTALL)
_OPENERS = frozenset("[{")


def _check_depth(text: str) -> None:
    """Raise FeedProtocolError when the brackets of the text nest deeper than MAX_DEPTH.

    Bound: the loop ends with the matches of the finite text, or at the first level over the limit.
    The json module never sees a text that fails here, so its recursion stays under MAX_DEPTH levels.
    """
    depth = 0
    for match in _TOKEN.finditer(text):
        token = match.group()
        if token[0] == '"':
            continue
        if token in _OPENERS:
            depth += 1
            if depth > MAX_DEPTH:
                raise FeedProtocolError(TOO_DEEP)
        else:
            depth -= 1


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


def parse_record(text: str) -> dict[str, Any]:
    """Parse one record. Raise FeedProtocolError for invalid JSON, a value that is no object, or deep nesting."""
    _check_depth(text)
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        raise FeedProtocolError(BAD_JSON) from None
    if not isinstance(value, dict):
        raise FeedProtocolError(NOT_AN_OBJECT)
    return _clean(value)
