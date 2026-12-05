"""Shared builders for the track model tests. No test here reads data/ or lab/."""

import copy
import functools
import json
from pathlib import Path
from typing import Any

from pitwall.trackmodel.data import TrackModel, parse_track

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
