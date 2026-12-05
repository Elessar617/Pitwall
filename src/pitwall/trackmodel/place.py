"""Place a lap distance on the outline, and cut the outline into points that leave no hole when drawn.

Standard library only. A MapPoint has the `x` and `y` that the `LocationPoint` protocol of the map code asks for.
"""

import math
from bisect import bisect_right
from dataclasses import dataclass
from itertools import accumulate, pairwise

from pitwall.trackmodel.data import TrackModel

# The draw points cut the closed outline into pieces of at most 1/DRAW_POINT_BUDGET of its length.
DRAW_POINT_BUDGET = 1_000

_BAD_DISTANCE = "point_at: distance_m must be a finite number"


@dataclass(slots=True)
class MapPoint:
    """A point in the units of the outline."""

    x: float
    y: float


def _segments(track: TrackModel) -> list[tuple[tuple[float, float], tuple[float, float], float]]:
    """Return (start, end, length) for each segment of the closed outline. The last vertex joins the first."""
    closed = (*track.outline, track.outline[0])
    return [(a, b, math.hypot(b[0] - a[0], b[1] - a[1])) for a, b in pairwise(closed)]


def point_at(track: TrackModel, distance_m: float) -> MapPoint:
    """Return the point on the closed outline at `distance_m` meters along the lap, modulo the lap.

    The outline length maps to the lap length, so one meter is `outline length / lap length` units. A segment of
    zero length is skipped. Raise ValueError when `distance_m` is not finite.
    """
    if not math.isfinite(distance_m):
        raise ValueError(_BAD_DISTANCE)
    moving = [segment for segment in _segments(track) if segment[2] > 0]
    ends = list(accumulate(length for _, _, length in moving))
    units = (distance_m % track.lap_length_m) / (track.lap_length_m / ends[-1])
    # The last segment takes the rest, so rounding at the end of the lap cannot leave the list.
    index = min(bisect_right(ends, units), len(moving) - 1)
    (x0, y0), (x1, y1), length = moving[index]
    share = min(1.0, (units - (ends[index - 1] if index else 0.0)) / length)
    return MapPoint(x0 + (x1 - x0) * share, y0 + (y1 - y0) * share)


def draw_points(track: TrackModel) -> tuple[MapPoint, ...]:
    """Return the vertices and the points between them, so that no gap passes 1/DRAW_POINT_BUDGET of the closed length.

    A segment of length L gives k = max(1, ceil(L / h)) points, with h the closed length over DRAW_POINT_BUDGET:
    its start, and the points at j / k of its length for j from 1 to k - 1. The result holds fewer than
    len(outline) + DRAW_POINT_BUDGET points.
    """
    segments = _segments(track)
    step = sum(length for _, _, length in segments) / DRAW_POINT_BUDGET
    points: list[MapPoint] = []
    # Bound: one pass over the segments, and the pieces of all segments sum to less than DRAW_POINT_BUDGET + len(outline).
    for (x0, y0), (x1, y1), length in segments:
        pieces = max(1, math.ceil(length / step))
        points.append(MapPoint(x0, y0))
        points.extend(MapPoint(x0 + (x1 - x0) * j / pieces, y0 + (y1 - y0) * j / pieces) for j in range(1, pieces))
    return tuple(points)
