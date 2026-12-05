"""Shared builders for the track model tests. No test here reads data/ or lab/."""

import copy
from typing import Any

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
