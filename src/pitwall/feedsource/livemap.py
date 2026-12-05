"""The map state of one feed connection: the circuit, the mini-sector layout and the last crossings of each driver.

Pure: no Textual import, no clock. The time of the map is the latest change stamp that it has seen.
"""

from collections.abc import Iterator
from itertools import islice
from typing import Any

from pitwall.f1feed import FeedState
from pitwall.feedsource.mapping import as_items, driver_number

# U3 bounds. A real field has 22 drivers, 3 sectors and 24 lines. The caps are about 3 times that or more.
MAX_TRACKED_DRIVERS = 64
MAX_CROSSINGS = 8
MAX_LAYOUT_LINES = 128
MAX_SECTORS = 8
MAX_READ_DRIVERS = 256
# A second update of one line within this many seconds is the same crossing (the spike rule).
DEDUP_S = 5.0


def circuit_key_of(state: FeedState) -> int | None:
    """Return `SessionInfo.Meeting.Circuit.Key` when it is an int (a bool is not), and None otherwise."""
    info = state.topics.get("SessionInfo")
    meeting = info.get("Meeting") if isinstance(info, dict) else None
    circuit = meeting.get("Circuit") if isinstance(meeting, dict) else None
    key = circuit.get("Key") if isinstance(circuit, dict) else None
    return key if type(key) is int else None


def _sector_sizes(body: Any) -> tuple[int, ...] | None:
    """Return the segment count of each sector of one driver, or None unless all sectors list a segment.

    Bound: at most MAX_SECTORS + 1 sectors are read, so a longer list is seen as too long and not walked.
    """
    sectors = as_items(body.get("Sectors")) if isinstance(body, dict) else []
    sizes = []
    for sector in sectors[: MAX_SECTORS + 1]:
        if not isinstance(sector, dict):
            return None
        sizes.append(len(as_items(sector.get("Segments"))))
    return tuple(sizes) if sizes and all(sizes) else None


def layout_of(timing: Any) -> tuple[int, ...] | None:
    """Return the segment count of each sector, from the first driver whose sectors all list a segment.

    `timing` is the TimingData topic. A dict with digit keys reads like a list. None covers a missing or hostile
    value, more than MAX_SECTORS sectors and more than MAX_LAYOUT_LINES lines. At most MAX_READ_DRIVERS drivers are read.
    """
    lines = timing.get("Lines") if isinstance(timing, dict) else None
    if not isinstance(lines, dict):
        return None
    for body in islice(lines.values(), MAX_READ_DRIVERS):
        sizes = _sector_sizes(body)
        if sizes is not None:
            return sizes if len(sizes) <= MAX_SECTORS and sum(sizes) <= MAX_LAYOUT_LINES else None
    return None


def _marked_segments(body: dict[Any, Any]) -> Iterator[tuple[int, int]]:
    """Yield (sector, segment) for each segment of one driver that has a non-zero int Status.

    Bound: at most MAX_SECTORS sectors and MAX_LAYOUT_LINES segments of each sector are read.
    """
    for sector_index, sector in enumerate(as_items(body.get("Sectors"))[:MAX_SECTORS]):
        if not isinstance(sector, dict):
            continue
        for segment_index, segment in enumerate(as_items(sector.get("Segments"))[:MAX_LAYOUT_LINES]):
            status = segment.get("Status") if isinstance(segment, dict) else None
            if type(status) is int and status != 0:
                yield sector_index, segment_index


def crossings_of(change: Any) -> list[tuple[int, int, int]]:
    """Return (driver, sector, segment) for each segment of a TimingData change with a non-zero int Status.

    The order is the feed order. A driver key that is not a driver number (1 to 3 ASCII digits, no leading zero) is
    skipped, and so is any body, sector or segment that is not a dict. At most MAX_READ_DRIVERS driver keys are read.
    """
    lines = change.get("Lines") if isinstance(change, dict) else None
    if not isinstance(lines, dict):
        return []
    found: list[tuple[int, int, int]] = []
    for key, body in islice(lines.items(), MAX_READ_DRIVERS):
        number = driver_number(key)
        if number is not None and isinstance(body, dict):
            found.extend((number, sector, segment) for sector, segment in _marked_segments(body))
    return found
