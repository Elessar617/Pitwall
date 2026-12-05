"""Shared builders for the track model tests. No test here reads the data folder or the lab folder."""

import copy
import functools
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pitwall.f1feed import FeedEvent, FeedState
from pitwall.trackmodel.data import TrackModel, parse_track
from pitwall.trackmodel.shipped import TrackProblem

GOLDEN = Path(__file__).parent / "fixtures" / "trackmodel" / "golden-v2.json"

# A square of 100 units a side: 4 vertices, a closed length of 400 units.
SQUARE_OUTLINE = [[0, 0], [100, 0], [100, 100], [0, 100]]


def valid_track_dict() -> dict[str, Any]:
    """Return a fresh valid data object: layout (2, 2), 3 lines, the square outline and a lap of 800 m."""
    return {
        "schema": 1,
        "circuit_key": 70,
        "lap_length_m": 800,
        "layout": [2, 2],
        "outline": copy.deepcopy(SQUARE_OUTLINE),
        "lines": [
            {"id": 0, "distance_m": 100, "reference_s": None},
            {"id": 1, "distance_m": 300.5, "reference_s": 2},
            {"id": 3, "distance_m": 700.25, "reference_s": 1.5},
        ],
    }


@functools.cache
def golden() -> dict[str, Any]:
    """Return the golden table of the spike code (tests/fixtures/trackmodel/golden-v2.json). Callers must not change it."""
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def golden_track() -> TrackModel:
    """Return the Yas Marina track of the golden table (the spike lines in meters)."""
    return parse_track(copy.deepcopy(golden()["track"]))


def synthetic_track() -> TrackModel:
    """Return the 6-line track of the golden synthetic cases: layout (2, 2, 2), a lap of 1000 m, line 4 with no reference."""
    return parse_track(copy.deepcopy(golden()["synthetic"]["track"]))


YAS_LAYOUT = (5, 9, 10)


def make_state(key: object = 70, layout: tuple[int, ...] | None = YAS_LAYOUT) -> FeedState:
    """Return a state with a circuit key (None leaves it out) and one driver that lists `layout` (None lists no sector)."""
    topics: dict[str, Any] = {"TimingData": {"Lines": {}}}
    if key is not None:
        topics["SessionInfo"] = {"Meeting": {"Circuit": {"Key": key}}}
    if layout is not None:
        sectors = [{"Segments": [{"Status": 0} for _ in range(size)]} for size in layout]
        topics["TimingData"] = {"Lines": {"1": {"Sectors": sectors}}}
    return FeedState(topics=topics, subscribed=frozenset(topics))


def line_change(driver: int, line_id: int, layout: tuple[int, ...] = YAS_LAYOUT, status: int = 2048) -> dict[str, Any]:
    """Return a TimingData change that sets the status of the mini-sector of `line_id` for one driver."""
    offset = 0
    for sector, size in enumerate(layout):
        if line_id < offset + size:
            segment = {str(line_id - offset): {"Status": status}}
            return {"Lines": {str(driver): {"Sectors": {str(sector): {"Segments": segment}}}}}
        offset += size
    raise ValueError(line_id)


def moment(epoch_seconds: float) -> datetime:
    """Return the UTC time of an epoch value. The value of a golden table rounds to the microsecond without change."""
    return datetime.fromtimestamp(epoch_seconds, UTC)


def change_event(topic: str, change: Any, epoch_seconds: float, state: FeedState) -> FeedEvent:
    """Return a change event with its stamp. `state` is the merged state after the change."""
    return FeedEvent("change", 1, topic, change, moment(epoch_seconds), state)


class GoldenLoader:
    """A track loader that serves the golden Yas Marina track for key 70 and another track for another key."""

    def __init__(self, **by_key: TrackModel | TrackProblem | Any) -> None:
        self.calls: list[int] = []
        self._by_key = {int(key.removeprefix("k")): value for key, value in by_key.items()}

    def __call__(self, key: int) -> Any:
        self.calls.append(key)
        if key in self._by_key:
            return self._by_key[key]
        return golden_track() if key == 70 else TrackProblem("unknown")
