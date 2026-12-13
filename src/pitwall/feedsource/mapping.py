"""Map the merged feed state to the models of the timing tower. Pure functions, no I/O."""

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Literal

from pitwall.errors import DataParseError
from pitwall.f1feed import FeedEvent, FeedState
from pitwall.f1feed.limits import MAX_LIST_ITEMS as MAX_LIST_ITEMS
from pitwall.openf1.models import (
    IntervalPoint,
    Lap,
    PitStop,
    PositionUpdate,
    RaceControlMessage,
    SessionDriver,
    Stint,
    parse_timestamp,
)
from pitwall.openf1.replay import KIND_PRIORITY, ReplayEvent
from pitwall.textsafe import clean_text, without_control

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
# A driver lists at most this many stints (a real race has 3 or 4), and a session at most this many race-control
# messages (the longest real race has 161). A list builder never visits more slots than its limit.
MAX_STINTS = 64
MAX_MESSAGES = 1_000
# A race-control message is cut to this many characters. The longest real message has about 120.
MAX_MESSAGE_CHARS = 500
# The fallback time of a message that has no valid Utc, when the code builds the book of a state and emits nothing.
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# `_kf` is a marker with no data. A topic that holds entries by key ignores it and does not count it.
# A change with `_kf` set to True is the whole topic of a new session, and it resets the book (see change_events).
_KEY_FRAME = "_kf"
# A session key is a whole number of 1 to this limit. Any other value is no key.
MAX_SESSION_KEY = 10**9
# A rise of the pit count gives one event for each new stop, up to this many for one change. A real session has under 8.
MAX_PIT_EVENTS = 8
# One change gives at most this many pit events over all cars, so a wide key frame cannot flood the replay.
MAX_PIT_EVENTS_PER_CHANGE = 64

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


def as_items(value: Any, limit: int = MAX_LIST_ITEMS) -> list[Any]:
    """Return the items of a feed list. The feed sends a list, or a dict with index keys, for the same field.

    A list keeps its None items. A dict reads by integer key, with None for each gap. A key that is not a text
    of ASCII digits, and an index of `limit` or more, is ignored. Any other value gives an empty list.
    The result holds at most `limit` items, and the input stays as it is. A caller bounds `limit` by MAX_LIST_ITEMS.
    """
    if isinstance(value, list):
        return list(value[:limit])
    if not isinstance(value, dict):
        return []
    # Bound: the loop runs once for each key of the finite dict.
    indexed = {index: item for key, item in value.items() if (index := _index_of(key)) is not None and index < limit}
    if not indexed:
        return []
    return [indexed.get(index) for index in range(min(max(indexed) + 1, limit))]


def parse_gap(value: Any) -> float | str | None:
    """Return a gap or interval as a float for `+12.345`, as text for a short text, and as None otherwise.

    None covers an empty value, a value that is not text, a text over MAX_GAP_TEXT characters, a text that
    reads as nan or inf and a text that is not printable ASCII. Control characters leave the text first, because
    it reaches a screen cell. Fullwidth and combining characters give None, because they break the column width.
    """
    if not isinstance(value, str) or len(value) > _MAX_SCAN_CHARS:
        return None
    text = without_control(value).strip()
    if not text or len(text) > MAX_GAP_TEXT or not (text.isascii() and text.isprintable()):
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


def driver_number(key: Any) -> int | None:
    """Return the driver number that a key names: 1 to 3 ASCII digits, no leading zero, value 1 to 999. Else None.

    Invariant: the key text equals str(number), so two keys never name one driver ("7" and "007").
    """
    if not isinstance(key, str) or not (key.isascii() and key.isdecimal()) or len(key) > _MAX_DRIVER_DIGITS:
        return None
    number = int(key)
    return number if 1 <= number <= MAX_DRIVER_NUMBER and key == str(number) else None


def _text(value: Any, limit: int = MAX_TEXT_CHARS) -> str | None:
    """Return a one-line feed text for a cell, or None for an empty or non-text value.

    The text has no control and no format character, and each run of white space is one space, so it holds no tab
    and no line break. It is cut to `limit`.
    """
    return clean_text(value, limit, fold=True)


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
        number = driver_number(key)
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
    # Bound: one pass over the items, and as_items holds at most MAX_STINTS of them.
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
    for key in sorted(lines, key=lambda k: (driver_number(k) or 0, str(k))):
        if key == _KEY_FRAME:
            continue
        number, entry = driver_number(key), lines[key]
        if number is None or not isinstance(entry, dict):
            skipped += 1
            continue
        found, dropped = _driver_stints(number, as_items(entry.get("Stints"), MAX_STINTS))
        stints.extend(found)
        skipped += dropped
    return Mapped(tuple(stints), skipped)


@dataclass(frozen=True)
class DriverRow:
    """The tower values of one driver, read from one TimingData line. A value that the line lacks is None."""

    position: int | None
    interval: float | str | None
    gap: float | str | None
    last_lap: float | None
    laps: int | None
    pits: int | None


EMPTY_ROW = DriverRow(None, None, None, None, None, None)


@dataclass(frozen=True)
class MapBook:
    """What the mapping emitted last: the row of each driver and the (time, text) of each race-control index. Nothing else grows."""

    rows: Mapping[int, DriverRow]
    messages: Mapping[int, tuple[datetime | None, str]]


def kind_of(session_type: str | None) -> Literal["practice", "race"]:
    """Return "race" for the session type "Race". Every other type, and a missing type, gives "practice"."""
    return "race" if session_type == "Race" else "practice"


def session_kind(state: FeedState) -> Literal["practice", "race"]:
    """Return the kind of the SessionInfo.Type of a whole state, read like the session type of the source."""
    info = state.topics.get("SessionInfo")
    return kind_of(clean_text(info.get("Type") if isinstance(info, dict) else None, MAX_TEXT_CHARS, fold=True))


def session_key_of(state: FeedState) -> int | None:
    """Return SessionInfo.Key when it is an int of 1 to MAX_SESSION_KEY. A bool, a text, a float and a missing key give None."""
    key = _value_of(state.topics.get("SessionInfo"), "Key")
    return key if type(key) is int and 1 <= key <= MAX_SESSION_KEY else None


def _value_of(holder: Any, key: str) -> Any:
    """Return holder[key] for a dict, and None for any other holder."""
    return holder.get(key) if isinstance(holder, dict) else None


def heartbeat_of(state: FeedState) -> datetime | None:
    """Return the UTC time of `Heartbeat.Utc`, or None when the topic or the time is missing or not valid.

    A time without an offset counts as UTC. A time that cannot convert to UTC (the date limit with an offset) gives None.
    """
    try:
        return parse_timestamp(_value_of(state.topics.get("Heartbeat"), "Utc"), "Utc").astimezone(UTC)
    except (DataParseError, OverflowError):
        return None


def driver_row(line: Any, kind: Literal["practice", "race"]) -> DriverRow:
    """Return the row of one TimingData line.

    A race reads the interval from IntervalToPositionAhead.Value and the gap from GapToLeader. Every other
    session reads TimeDiffToPositionAhead and TimeDiffToFastest. A value of another type gives None.
    """
    if not isinstance(line, dict):
        return EMPTY_ROW
    if kind == "race":
        interval_raw = _value_of(line.get("IntervalToPositionAhead"), "Value")
        gap_raw = line.get("GapToLeader")
    else:
        interval_raw = line.get("TimeDiffToPositionAhead")
        gap_raw = line.get("TimeDiffToFastest")
    return DriverRow(
        position=parse_position(line.get("Position")),
        interval=parse_gap(interval_raw),
        gap=parse_gap(gap_raw),
        last_lap=parse_lap_time(_value_of(line.get("LastLapTime"), "Value")),
        laps=_count(line.get("NumberOfLaps")),
        pits=_count(line.get("NumberOfPitStops")),
    )


def driver_rows(state: FeedState, kind: Literal["practice", "race"] | None = None) -> dict[int, DriverRow]:
    """Return the row of each driver that TimingData holds. An invalid key and a non-dict line are left out.

    The kind is that of the SessionInfo.Type of the state, unless the caller gives the kind of its session.
    """
    kind = kind or session_kind(state)
    # Bound: one pass over the finite Lines dict. A valid key is 1 to 999, so the result holds at most 999 rows.
    return {
        number: driver_row(line, kind)
        for key, line in _entries(state, "TimingData").items()
        if (number := driver_number(key)) is not None and isinstance(line, dict)
    }


def _message_utc(value: Any) -> datetime | None:
    """Return the time of a race-control message, or None when its Utc is not a time."""
    try:
        return parse_timestamp(value, "Utc")
    except DataParseError:
        return None


def _message_events(
    state: FeedState, seen: Mapping[int, tuple[datetime | None, str]], ts: datetime
) -> tuple[dict[int, tuple[datetime | None, str]], list[ReplayEvent]]:
    """Return the (time, text) of each message with a text, and an event for each one that `seen` lacks or holds changed.

    The result holds at most MAX_MESSAGES entries of at most MAX_MESSAGE_CHARS characters each.
    A message with no valid time takes the event time `ts`, and that fallback is no part of its identity.
    """
    topic = state.topics.get("RaceControlMessages")
    signatures: dict[int, tuple[datetime | None, str]] = {}
    found: list[ReplayEvent] = []
    # Bound: as_items holds at most MAX_MESSAGES items.
    for index, item in enumerate(as_items(_value_of(topic, "Messages"), MAX_MESSAGES)):
        text = _text(_value_of(item, "Message"), MAX_MESSAGE_CHARS)
        if text is None:
            continue
        utc = _message_utc(item.get("Utc"))
        signatures[index] = (utc, text)
        if seen.get(index) == signatures[index]:
            continue
        when = utc or ts
        payload = RaceControlMessage(
            when,
            text,
            _text(item.get("Category")),
            _text(item.get("Flag")),
            _text(item.get("Scope")),
            _count(item.get("Lap")),
            None,
        )
        found.append(ReplayEvent(when, "race_control", payload))
    return signatures, found


def _sorted(events: list[ReplayEvent]) -> list[ReplayEvent]:
    """Sort events like merge_events of the replay engine: by time, kind priority and driver number."""
    return sorted(events, key=lambda e: (e.ts, KIND_PRIORITY[e.kind], getattr(e.payload, "driver_number", None) or -1))


def pit_stops(old: int | None, new: int | None, budget: int) -> int:
    """Return the count of pit events for a pit count that goes from `old` to `new`.

    A count that the old row lacks is 0. A fall, an unchanged count and a missing count give 0. A rise of more than
    MAX_PIT_EVENTS in one change gives 0 (a count that jumps is not a list of stops). Else the rise, up to `budget`.
    """
    rise = 0 if new is None else new - (old or 0)
    if not 0 < rise <= MAX_PIT_EVENTS:
        return 0
    return min(rise, max(budget, 0))


def _row_events(
    number: int, old: DriverRow, new: DriverRow, ts: datetime, *, pit_limit: int = MAX_PIT_EVENTS
) -> list[ReplayEvent]:
    """Return one event for each field of the row that differs from the old row.

    A position and a lap time that the new row lacks emit nothing, because the models hold no empty value for them.
    A gap that the new row lacks emits an interval event with no value, so the tower shows no stale gap.
    A rise of the pit count gives one event for each new stop (see pit_stops), up to `pit_limit`.
    With `pit_limit` 0 (a snapshot) the row gives no pit event.
    """
    events: list[ReplayEvent] = []
    if new.position is not None and new.position != old.position:
        events.append(ReplayEvent(ts, "position", PositionUpdate(ts, number, new.position)))
    if (new.interval, new.gap) != (old.interval, old.gap):
        events.append(ReplayEvent(ts, "interval", IntervalPoint(ts, number, new.gap, new.interval)))
    if new.last_lap is not None and new.last_lap != old.last_lap:
        done = Lap(number, new.laps, None, new.last_lap)
        events.append(ReplayEvent(ts, "lap_completed", done))
    if new.laps is not None and new.laps != old.laps:
        events.append(ReplayEvent(ts, "lap_started", Lap(number, new.laps + 1, ts, None)))
    lap = None if new.laps is None else new.laps + 1
    events.extend(
        ReplayEvent(ts, "pit", PitStop(ts, number, lap, None)) for _ in range(pit_stops(old.pits, new.pits, pit_limit))
    )
    return events


def book_from_state(state: FeedState, previous: MapBook | None = None) -> MapBook:
    """Return the book that matches a whole state: its rows and the (time, text) of its race-control messages.

    With the `previous` book of the same session, a row keeps the highest pit count that the car showed, so a count
    that falls and returns gives no second event. Bound: one pass over at most 999 rows.
    """
    signatures, _ = _message_events(state, {}, _EPOCH)
    rows = driver_rows(state)
    if previous is not None:
        rows = {
            number: replace(row, pits=_highest(previous.rows.get(number, EMPTY_ROW).pits, row.pits))
            for number, row in rows.items()
        }
    return MapBook(rows, signatures)


def _row_base_events(
    state: FeedState, ts: datetime, kind: Literal["practice", "race"] | None = None
) -> list[ReplayEvent]:
    """Return the events of the TimingData rows of a whole state, with no pit event."""
    events: list[ReplayEvent] = []
    # Bound: one pass over at most 999 rows.
    for number, row in sorted(driver_rows(state, kind).items()):
        events.extend(_row_events(number, EMPTY_ROW, row, ts, pit_limit=0))
    return events


def snapshot_events(state: FeedState, ts: datetime) -> list[ReplayEvent]:
    """Return the events of a whole state, sorted like the replay engine. A snapshot gives no pit event.

    A row gives an event for each field that is not None. A race-control message gives an event with its Utc time.
    """
    return _sorted([*_row_base_events(state, ts), *_message_events(state, {}, ts)[1]])


def rebase_timing(
    book: MapBook, state: FeedState, ts: datetime, kind: Literal["practice", "race"]
) -> tuple[MapBook, list[ReplayEvent]]:
    """Return the book and the events of the TimingData of a whole state that replaces the old rows.

    The rows come from the state alone, read as the `kind` of the session, so no old value stays. The pit counts are
    the new base line and give no event.
    """
    return MapBook(driver_rows(state, kind), book.messages), _sorted(_row_base_events(state, ts, kind))


def is_key_frame(change: Any) -> bool:
    """Return True for a dict change whose `_kf` is True. False, "true", 1 and None are no key frame."""
    return isinstance(change, dict) and change.get(_KEY_FRAME) is True


def _highest(old: int | None, new: int | None) -> int | None:
    """Return the larger of two pit counts, and None only when both are None. A count that falls or reads None never lowers it."""
    counts = [count for count in (old, new) if count is not None]
    return max(counts) if counts else None


def _timing_change(
    book: MapBook, event: FeedEvent, ts: datetime, kind: Literal["practice", "race"]
) -> tuple[MapBook, list[ReplayEvent]]:
    """Re-derive the row of each driver that the change names, from the merged state, and diff it with the book.

    The stored pit count rises only by the stops that gave an event, so a stop that the budget held back comes with
    the next change that names the car. A count that jumps by more than MAX_PIT_EVENTS, falls, or reads None changes nothing.
    """
    lines = _value_of(event.change, "Lines")
    state_lines = _entries(event.state, "TimingData")
    rows = dict(book.rows)
    budget = MAX_PIT_EVENTS_PER_CHANGE
    events: list[ReplayEvent] = []
    # Bound: one pass over the keys of the change, which the feed client limits to MAX_DICT_KEYS.
    for key in lines if isinstance(lines, dict) else ():
        number = driver_number(key)
        line = state_lines.get(key)
        if number is None or not isinstance(line, dict):
            continue
        new, old = driver_row(line, kind), rows.get(number, EMPTY_ROW)
        found = _row_events(number, old, new, ts, pit_limit=budget)
        stops = sum(1 for found_event in found if found_event.kind == "pit")
        budget -= stops
        events.extend(found)
        rows[number] = replace(new, pits=_next_pits(old.pits, new.pits, stops))
    return MapBook(rows, book.messages), _sorted(events)


def _next_pits(old: int | None, new: int | None, stops: int) -> int | None:
    """Return the stored pit count after a change: the old count plus the stops that gave an event.

    A car that shows a count of 0 for the first time stores 0. A car with no count stays at None until it has one.
    """
    if stops:
        return (old or 0) + stops
    return 0 if old is None and new == 0 else old


def _message_change(book: MapBook, event: FeedEvent, ts: datetime) -> tuple[MapBook, list[ReplayEvent]]:
    """Return the events of the messages that the merged state holds and the book has not emitted yet."""
    signatures, found = _message_events(event.state, book.messages, ts)
    return MapBook(book.rows, signatures), _sorted(found)


def change_events(
    book: MapBook, event: FeedEvent, kind: Literal["practice", "race"] | None = None
) -> tuple[MapBook, list[ReplayEvent]]:
    """Return the new book and the replay events of one change. The code reads the merged state, never the partial change.

    A TimingData change re-derives each driver that it names. A key frame changes nothing in the book: a pit count
    is the highest that the car showed, and only a session switch of the source resets the rows. A
    RaceControlMessages change emits each index that is new or holds another time or text. The book then holds the
    messages of the merged state. The row reader takes `kind` from the caller, or from the merged state when it is None.
    Every other topic gives no event. The event, its change and its state stay as they are.
    """
    ts = event.timestamp
    if event.kind != "change" or ts is None:
        return book, []
    if event.topic == "TimingData":
        return _timing_change(book, event, ts, kind or session_kind(event.state))
    if event.topic == "RaceControlMessages":
        return _message_change(book, event, ts)
    return book, []
