"""Map the merged feed state to the models of the timing tower. Pure functions, no I/O."""

import math
import re
from typing import Any

from pitwall.f1feed.limits import MAX_LIST_ITEMS as MAX_LIST_ITEMS
from pitwall.textsafe import without_control

# A gap or an interval shows as a number or as a short text, such as "1 LAP". A longer text is not a gap.
MAX_GAP_TEXT = 16
# A text over this size is dropped before any other work, so a hostile value costs no time.
_MAX_SCAN_CHARS = 256
# An index with more digits than this passes MAX_LIST_ITEMS, so the code never builds a huge int.
_MAX_INDEX_DIGITS = 9
MAX_LAP_TIME_S = 86_400.0
_MAX_POSITION = 99

_GAP_NUMBER = re.compile(r"[+-]?[0-9]{1,9}(?:\.[0-9]{1,9})?")
_LAP_TIME = re.compile(r"(?:(?P<minutes>[0-9]{1,4}):)?(?P<seconds>[0-9]{1,2})\.(?P<fraction>[0-9]{1,3})")
_POSITION = re.compile(r"[0-9]{1,2}")


def _index_of(key: Any) -> int | None:
    """Return the list index that a key names, or None. Only a text of ASCII digits names an index."""
    if not isinstance(key, str) or not (key.isascii() and key.isdecimal()):
        return None
    digits = key.lstrip("0") or "0"
    if len(digits) > _MAX_INDEX_DIGITS:
        return None
    return int(digits)


def as_items(value: Any) -> list[Any]:
    """Return the items of a feed list. The feed sends a list, or a dict with index keys, for the same field.

    A list keeps its None items. A dict reads by integer key, with None for each gap. A key that is not a text
    of ASCII digits, and an index of MAX_LIST_ITEMS or more, is ignored. Any other value gives an empty list.
    The result holds at most MAX_LIST_ITEMS items, and the input stays as it is.
    """
    if isinstance(value, list):
        return list(value[:MAX_LIST_ITEMS])
    if not isinstance(value, dict):
        return []
    # Bound: the loop runs once for each key of the finite dict.
    indexed = {
        index: item for key, item in value.items() if (index := _index_of(key)) is not None and index < MAX_LIST_ITEMS
    }
    if not indexed:
        return []
    return [indexed.get(index) for index in range(max(indexed) + 1)]


def parse_gap(value: Any) -> float | str | None:
    """Return a gap or interval as a float for `+12.345`, as text for a short text, and as None otherwise.

    None covers an empty value, a value that is not text, a text over MAX_GAP_TEXT characters and a text that
    reads as nan or inf. Control characters leave the text, because it reaches a screen cell.
    """
    if not isinstance(value, str) or len(value) > _MAX_SCAN_CHARS:
        return None
    text = without_control(value).strip()
    if not text or len(text) > MAX_GAP_TEXT:
        return None
    if _GAP_NUMBER.fullmatch(text):
        number = float(text)
        return number if math.isfinite(number) else None
    if _is_non_finite_word(text):
        return None
    return text


def _is_non_finite_word(text: str) -> bool:
    """Return True for a text that Python reads as nan or inf. No gap uses these words."""
    try:
        return not math.isfinite(float(text))
    except ValueError:
        return False


def parse_lap_time(value: Any) -> float | None:
    """Return the seconds of a lap time such as `1:29.510`, or None for any other value.

    The result is at most MAX_LAP_TIME_S. The sum runs in whole milliseconds, so `1:29.510` gives 89.51 exactly.
    """
    if not isinstance(value, str) or len(value) > _MAX_SCAN_CHARS:
        return None
    match = _LAP_TIME.fullmatch(value)
    if match is None:
        return None
    seconds = int(match["seconds"])
    if seconds > 59:
        return None
    fraction = match["fraction"].ljust(3, "0")
    millis = ((int(match["minutes"] or 0) * 60 + seconds) * 1000) + int(fraction)
    total = millis / 1000
    return total if total <= MAX_LAP_TIME_S else None


def parse_position(value: Any) -> int | None:
    """Return a race position of 1 to 99 from its text, or None for anything else."""
    if not isinstance(value, str) or _POSITION.fullmatch(value) is None:
        return None
    position = int(value)
    return position if 1 <= position <= _MAX_POSITION else None
