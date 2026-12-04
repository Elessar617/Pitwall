"""Map the merged feed state to the models of the timing tower. Pure functions, no I/O."""

import math
import re
from dataclasses import dataclass
from typing import Any

from pitwall.f1feed import FeedState
from pitwall.f1feed.limits import MAX_LIST_ITEMS as MAX_LIST_ITEMS
from pitwall.openf1.models import SessionDriver, Stint
from pitwall.textsafe import without_control

# A gap or an interval shows as a number or as a short text, such as "1 LAP". A longer text is not a gap.
MAX_GAP_TEXT = 16
# A text over this size is dropped before any other work, so a hostile value costs no time.
_MAX_SCAN_CHARS = 256
# An index with more digits than this passes MAX_LIST_ITEMS, so the code never builds a huge int.
_MAX_INDEX_DIGITS = 9
MAX_LAP_TIME_S = 86_400.0
_MAX_POSITION = 99
# A driver number is 1 to 999, so a session holds at most 999 drivers. A key of 4 digits or more is not a driver.
MAX_DRIVER_NUMBER = 999
_MAX_DRIVER_DIGITS = 3
# A lap count, a pit count and a tyre age are whole numbers from 0 to this limit. A real race has under 100 laps.
MAX_COUNT = 999
# A name or a compound is cut to this many characters. The tower shows the first letter or a three-letter code.
MAX_TEXT_CHARS = 64
# `_kf` is a marker with no data. A topic that holds entries by key ignores it and does not count it.
_KEY_FRAME = "_kf"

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


@dataclass(frozen=True)
class Mapped[T]:
    """The models that a mapping built, and the count of feed entries that it dropped."""

    items: tuple[T, ...]
    skipped: int


def _driver_number(key: Any) -> int | None:
    """Return the driver number that a key names: 1 to 3 ASCII digits with a value of 1 to 999. Else None."""
    if not isinstance(key, str) or not (key.isascii() and key.isdecimal()) or len(key) > _MAX_DRIVER_DIGITS:
        return None
    number = int(key)
    return number if 1 <= number <= MAX_DRIVER_NUMBER else None


def _text(value: Any) -> str | None:
    """Return a feed text without control characters and cut to MAX_TEXT_CHARS, or None for an empty or non-text value."""
    if not isinstance(value, str):
        return None
    cleaned = without_control(value[: MAX_TEXT_CHARS * 2]).strip()[:MAX_TEXT_CHARS]
    return cleaned or None


def _count(value: Any, limit: int = MAX_COUNT) -> int | None:
    """Return a whole number of 0 to `limit`, or None. A bool is not a number here."""
    if type(value) is not int or not 0 <= value <= limit:
        return None
    return value


def _entries(state: FeedState, topic: str) -> dict[Any, Any]:
    """Return the `Lines` dict of a topic (or the topic itself for DriverList), or an empty dict for any other shape."""
    value = state.topics.get(topic)
    if topic != "DriverList":
        value = value.get("Lines") if isinstance(value, dict) else None
    return value if isinstance(value, dict) else {}


def _driver_of(number: int, entry: Any) -> SessionDriver | None:
    """Return the driver of a DriverList entry, or None when a name or a team is missing."""
    if not isinstance(entry, dict):
        return None
    acronym, full_name, team = _text(entry.get("Tla")), _text(entry.get("FullName")), _text(entry.get("TeamName"))
    if acronym is None or full_name is None or team is None:
        return None
    return SessionDriver(number, acronym, full_name, team, _text(entry.get("TeamColour")))


def drivers_from_state(state: FeedState) -> Mapped[SessionDriver]:
    """Return a SessionDriver for each valid DriverList entry, sorted by number. Count each other entry as skipped.

    A key that is not 1 to 3 ASCII digits, a second entry for a number, a non-dict entry and an entry with no
    name, no code or no team are skipped. The `_kf` marker is no entry.
    """
    drivers: dict[int, SessionDriver] = {}
    skipped = 0
    # Bound: one pass over the finite DriverList dict. The result holds at most MAX_DRIVER_NUMBER drivers.
    for key, entry in _entries(state, "DriverList").items():
        if key == _KEY_FRAME:
            continue
        number = _driver_number(key)
        driver = None if number is None else _driver_of(number, entry)
        if driver is None or number in drivers:
            skipped += 1
            continue
        drivers[driver.driver_number] = driver
    return Mapped(tuple(drivers[number] for number in sorted(drivers)), skipped)


def _driver_stints(number: int, items: list[Any]) -> tuple[list[Stint], int]:
    """Return the stints of one driver and the count of skipped items.

    The stint number is the place of the item in the list, from 1. A stint lasts max(1, TotalLaps - StartLaps)
    laps, or 1 lap when a count is missing, and it starts after the laps of the earlier stints.
    """
    stints: list[Stint] = []
    skipped = 0
    lap_start = 1
    # Bound: one pass over the items, and as_items holds at most MAX_LIST_ITEMS of them.
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            skipped += 1
            continue
        start_laps, total_laps = _count(item.get("StartLaps")), _count(item.get("TotalLaps"))
        laps = 1 if start_laps is None or total_laps is None else max(1, total_laps - start_laps)
        lap_end = lap_start + laps - 1
        stints.append(Stint(number, index, _text(item.get("Compound")), lap_start, lap_end, start_laps))
        lap_start = lap_end + 1
    return stints, skipped


def stints_from_state(state: FeedState) -> Mapped[Stint]:
    """Return the Stint items of all drivers of TimingAppData, sorted by driver and stint number.

    Count each driver entry and each stint item that the mapping skips.
    """
    stints: list[Stint] = []
    skipped = 0
    lines = _entries(state, "TimingAppData")
    # Bound: one pass over the finite Lines dict.
    for key in sorted(lines, key=lambda k: (_driver_number(k) or 0, str(k))):
        if key == _KEY_FRAME:
            continue
        number, entry = _driver_number(key), lines[key]
        if number is None or not isinstance(entry, dict):
            skipped += 1
            continue
        found, dropped = _driver_stints(number, as_items(entry.get("Stints")))
        stints.extend(found)
        skipped += dropped
    return Mapped(tuple(stints), skipped)
