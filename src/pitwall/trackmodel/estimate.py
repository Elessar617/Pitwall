"""The V2 estimator: the distance of a car along the lap from its last crossings. Standard library only.

A port of `estimate_variant` of the frozen spike code with `rare_only` false and `pace` true. The constants and the
order of the checks are the spike ones, and tests/fixtures/trackmodel/golden-v2.json pins the result to 0.001 m.
"""

import math
from bisect import bisect_right
from collections.abc import Sequence

from pitwall.trackmodel.data import TrackModel

STALE_S = 120.0  # no crossing for longer than this: the car is not running, so no estimate
MAX_MISSED_LINES = 2  # the walk passes at most this many lines that did not report
HOLD_FRACTION = 0.97  # a late car waits just before the next timing line
MAX_DURATION_S = 60.0  # a longer mini-sector time is a stop, not a pace
PACE_MIN = 0.7  # the pace ratio stays in the range PACE_MIN to PACE_MAX
PACE_MAX = 3.0
MAX_PACE_LINES = 3  # the pace ratio uses at most this many reference times between two crossings

_BAD_MOMENT = "estimate_distance: moment must be a finite number"


def _pace_ratio(
    counted: list[int], reference: dict[int, float], crossings: Sequence[tuple[int, float]], last: int
) -> float:
    """Return the time of the last timed stretch of the car, divided by its reference time. 1.0 when it has none.

    Bound: the loop runs `steps` times, and `steps` is at most MAX_PACE_LINES.
    """
    if last < 1:
        return 1.0
    (k0, t0), (k1, t1) = crossings[last - 1], crossings[last]
    order = {line_id: place for place, line_id in enumerate(counted)}
    if k0 not in order or k1 not in order:
        return 1.0
    steps = (order[k1] - order[k0]) % len(counted)
    if steps == 0 or steps > MAX_PACE_LINES or t1 - t0 > MAX_DURATION_S * MAX_PACE_LINES:
        return 1.0
    expected = 0.0
    here = k0
    for _ in range(steps):
        here = counted[(order[here] + 1) % len(counted)]
        if here not in reference:
            return 1.0
        expected += reference[here]
    return min(PACE_MAX, max(PACE_MIN, (t1 - t0) / expected))


def estimate_distance(track: TrackModel, crossings: Sequence[tuple[int, float]], moment: float) -> float | None:
    """Return the distance in meters along the lap at `moment`, or None when the car has no estimate.

    `crossings` are (line id, epoch seconds) pairs in time order, and `moment` is epoch seconds. The last crossing
    at or before `moment` starts the walk. None covers: no crossing yet, a last crossing more than STALE_S old,
    a last line that the track does not list, and a next line with no reference time. Raise ValueError when
    `moment` is not finite.
    """
    if not math.isfinite(moment):
        raise ValueError(_BAD_MOMENT)
    known = bisect_right(crossings, moment, key=lambda crossing: crossing[1])
    if known == 0:
        return None
    line_id, crossed = crossings[known - 1]
    lines = {line.id: line.distance_m for line in track.lines}
    if moment - crossed > STALE_S or line_id not in lines:
        return None
    counted = [line.id for line in track.lines]
    reference = {line.id: line.reference_s for line in track.lines if line.reference_s is not None}
    ratio = _pace_ratio(counted, reference, crossings, known - 1)
    return _walk(track.lap_length_m, (lines, counted, reference), line_id, moment - crossed, ratio)


def _walk(
    lap_m: float, tables: tuple[dict[int, float], list[int], dict[int, float]], start: int, elapsed: float, ratio: float
) -> float | None:
    """Walk from the line `start` with the reference times, scaled by `ratio`. Return meters along the lap or None.

    Bound: the loop runs at most MAX_MISSED_LINES + 1 times. The last pass cannot walk, so a late car holds at 97%
    of the leg that it is in.
    """
    lines, counted, reference = tables
    place = {line_id: index for index, line_id in enumerate(counted)}
    here, arc = start, 0.0
    for step in range(MAX_MISSED_LINES + 1):
        following = counted[(place[here] + 1) % len(counted)]
        if following not in reference:
            return None
        arc = (lines[following] - lines[here]) % lap_m
        need = reference[following] * ratio
        if elapsed < need:
            return (lines[here] + elapsed / need * arc) % lap_m
        if step == MAX_MISSED_LINES:
            break
        elapsed -= need
        here = following
    return (lines[here] + HOLD_FRACTION * arc) % lap_m
