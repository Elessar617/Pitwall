"""The map state of one feed connection: the circuit, the mini-sector layout and the last crossings of each driver.

Pure: no Textual import, no clock. The time of the map is the latest change stamp that it has seen.
"""

from collections import deque
from collections.abc import Callable, Iterator
from datetime import datetime
from itertools import accumulate, islice
from typing import Any

from pitwall.f1feed import FeedEvent, FeedState
from pitwall.feedsource.mapping import as_items, driver_number
from pitwall.feedsource.notices import MAP_BAD_DATA, MAP_LAYOUT, MAP_NO_CIRCUIT
from pitwall.trackmodel import MapPoint, TrackModel, TrackProblem, estimate_distance, point_at

# U3 bounds. A real field has 22 drivers, 3 sectors and 24 lines. The caps are about 3 times that or more.
MAX_TRACKED_DRIVERS = 64
MAX_CROSSINGS = 8
MAX_LAYOUT_LINES = 128
MAX_SECTORS = 8
MAX_READ_DRIVERS = 256
# A second update of one line within this many seconds is the same crossing (the spike rule).
DEDUP_S = 5.0
# One change stamp moves the clock by at most this many seconds. A hostile far-future stamp cannot freeze the map.
MAX_CLOCK_STEP_S = 150.0


def circuit_of(info: Any) -> dict[str, Any]:
    """Return `Meeting.Circuit` of a SessionInfo topic or of a SessionInfo change, or an empty dict when it is no dict."""
    meeting = info.get("Meeting") if isinstance(info, dict) else None
    circuit = meeting.get("Circuit") if isinstance(meeting, dict) else None
    return circuit if isinstance(circuit, dict) else {}


def circuit_key_of(state: FeedState) -> int | None:
    """Return `SessionInfo.Meeting.Circuit.Key` when it is an int (a bool is not), and None otherwise."""
    key = circuit_of(state.topics.get("SessionInfo")).get("Key")
    return key if type(key) is int else None


def _sector_sizes(body: Any) -> tuple[int, ...] | None:
    """Return the segment count of each sector of one driver, or None unless all sectors list a segment.

    Bound: at most MAX_SECTORS + 1 sectors are read, so a longer list is seen as too long and not walked.
    """
    sectors = as_items(body.get("Sectors"), MAX_SECTORS + 1) if isinstance(body, dict) else []
    sizes = []
    for sector in sectors[: MAX_SECTORS + 1]:
        if not isinstance(sector, dict):
            return None
        sizes.append(len(as_items(sector.get("Segments"), MAX_LAYOUT_LINES + 1)))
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
    for sector_index, sector in enumerate(as_items(body.get("Sectors"), MAX_SECTORS)):
        if not isinstance(sector, dict):
            continue
        for segment_index, segment in enumerate(as_items(sector.get("Segments"), MAX_LAYOUT_LINES)):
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


Loader = Callable[[int], TrackModel | TrackProblem]

_NAIVE_TIME = "LiveMap.observe: the time of a change must be an aware datetime"


class LiveMap:
    """The map state of one feed connection: the track, a text that says why there is none, and the crossings.

    `track` is the TrackModel of the circuit, kept while the layout of the feed is not yet the one of the track.
    `text` is a MAP_* text, or None when the map works or before a snapshot. The map works when `track` is set and
    `text` is None. `clock` is the latest change stamp in epoch seconds (or the seed), held to MAX_CLOCK_STEP_S ahead of the clock for each stamp. The map reads no wall clock.
    `ignored` counts the crossings that the bounds or the order rule refused. One LiveMap serves one thread.
    """

    def __init__(self, load: Loader | None) -> None:
        self._load = load
        self.track: TrackModel | None = None
        self.text: str | None = None
        self.key: int | None = None
        self.clock: float | None = None
        self.ignored = 0
        self._offsets: tuple[int, ...] = ()
        self._line_ids: frozenset[int] = frozenset()
        self._crossings: dict[int, deque[tuple[int, float]]] = {}
        self._last_seen: dict[int, dict[int, float]] = {}

    @classmethod
    def empty(cls) -> "LiveMap":
        """Return the map of a source that has seen no snapshot: no track, no text, no marker."""
        return cls(None)

    @classmethod
    def open(cls, state: FeedState, load: Loader, seed: datetime | None = None) -> "LiveMap":
        """Return the map of a snapshot. It takes no crossing from the snapshot, because the statuses there are old.

        `seed` is an aware time that sets the clock. With a seed the first stamp moves the clock by at most
        MAX_CLOCK_STEP_S, like each later stamp. With no seed the first stamp sets the clock with no check.
        """
        live = cls(load)
        if seed is not None:
            live.clock = seed.timestamp()
        live._open_from(state, load)
        return live

    @property
    def tracked_drivers(self) -> int:
        return len(self._crossings)

    @property
    def stored_crossings(self) -> int:
        return sum(len(history) for history in self._crossings.values())

    @property
    def seen_lines(self) -> int:
        return sum(len(seen) for seen in self._last_seen.values())

    def crossings(self, driver: int) -> tuple[tuple[int, float], ...]:
        """Return the stored (line id, epoch seconds) crossings of a driver, oldest first."""
        return tuple(self._crossings.get(driver, ()))

    def _open_from(self, state: FeedState, load: Loader) -> None:
        """Read the key and the layout of `state`, and call the loader once for a key. Clear all crossings."""
        self.key = circuit_key_of(state)
        self.track, self.text = None, None
        self._crossings, self._last_seen = {}, {}
        if self.key is None:
            self.text = MAP_NO_CIRCUIT
            return
        outcome = load(self.key)
        if isinstance(outcome, TrackModel) and outcome.key == self.key:
            self.track = outcome
            self._line_ids = frozenset(line.id for line in outcome.lines)
            self._offsets = tuple(accumulate(outcome.layout, initial=0))
            self._check_layout(state.topics.get("TimingData"))
        elif isinstance(outcome, TrackProblem) and outcome.reason == "unknown":
            self.text = MAP_NO_CIRCUIT
        else:
            self.text = MAP_BAD_DATA

    def _check_layout(self, timing: Any) -> None:
        """Make the map ready when the feed lists the layout of the track. Otherwise the text is MAP_LAYOUT."""
        layout = layout_of(timing)
        self.text = None if self.track is not None and layout == self.track.layout else MAP_LAYOUT

    def observe(self, event: FeedEvent, at: datetime) -> None:
        """Take one change event with its UTC stamp `at`. Raise ValueError when `at` is not aware.

        The clock moves in every state, never goes back and moves at most MAX_CLOCK_STEP_S for one stamp. With no seed
        the first stamp after `open` sets the clock with no check, so a far first stamp holds the clock until the map
        opens again (the next snapshot, restart or switch). A seeded map checks the first stamp like each later one. A SessionInfo change with a new circuit key opens the map
        again. While the map waits for its layout, each TimingData change reads the layout of the merged state again.
        Any `change` value is safe: the readers skip what they do not know.
        """
        if at.tzinfo is None:
            raise ValueError(_NAIVE_TIME)
        if event.kind != "change":
            return
        stamp = at.timestamp()
        # The first stamp sets the clock. Each later stamp moves it forward by at most MAX_CLOCK_STEP_S.
        if self.clock is None:
            self.clock = stamp
        elif stamp > self.clock:
            self.clock = min(stamp, self.clock + MAX_CLOCK_STEP_S)
        stamp = min(stamp, self.clock)
        if self._load is None:
            return
        if event.topic == "SessionInfo" and circuit_key_of(event.state) != self.key:
            self._open_from(event.state, self._load)
        elif event.topic == "TimingData" and self.track is not None:
            self._take_timing(event, stamp)

    def _take_timing(self, event: FeedEvent, stamp: float) -> None:
        if self.text is not None:
            self._check_layout(event.state.topics.get("TimingData"))
        if self.text is not None:
            return
        for driver, sector, segment in crossings_of(event.change):
            line_id = self._line_of(sector, segment)
            if line_id is not None:
                self._store(driver, line_id, stamp)

    def _line_of(self, sector: int, segment: int) -> int | None:
        """Return the line id of a mini-sector, or None when the layout has no such mini-sector or the track lacks the line."""
        if self.track is None or sector >= len(self.track.layout) or segment >= self.track.layout[sector]:
            return None
        line_id = self._offsets[sector] + segment
        return line_id if line_id in self._line_ids else None

    def _store(self, driver: int, line_id: int, stamp: float) -> None:
        """Keep a crossing, with the bounds of U3. A late crossing and a 65th driver count in `ignored`.

        A repeat of one line within DEDUP_S is dropped, and it renews the time of that line (the spike rule).
        """
        history = self._crossings.get(driver)
        if history is None:
            if len(self._crossings) >= MAX_TRACKED_DRIVERS:
                self.ignored += 1
                return
            history = self._crossings[driver] = deque(maxlen=MAX_CROSSINGS)
            self._last_seen[driver] = {}
        if history and stamp < history[-1][1]:
            self.ignored += 1
            return
        seen = self._last_seen[driver]
        repeated = line_id in seen and stamp - seen[line_id] <= DEDUP_S
        seen[line_id] = stamp
        if not repeated:
            history.append((line_id, stamp))

    def distances(self) -> dict[int, float]:
        """Return the V2 distance in meters at the clock, for each driver that has an estimate."""
        track, clock = self.track, self.clock
        if track is None or self.text is not None or clock is None:
            return {}
        found: dict[int, float] = {}
        for driver in sorted(self._crossings):
            distance = estimate_distance(track, tuple(self._crossings[driver]), clock)
            if distance is not None:
                found[driver] = distance
        return found

    def markers(self) -> dict[int, MapPoint]:
        """Return the point on the outline of each driver that has an estimate."""
        track = self.track
        if track is None:
            return {}
        return {driver: point_at(track, distance) for driver, distance in self.distances().items()}
