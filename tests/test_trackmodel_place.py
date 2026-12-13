"""Placement of a lap distance on the outline, and the draw points (SPEC 24, criteria 10, 11 and 38)."""

import ast
import math
import sys
from itertools import pairwise
from pathlib import Path

import pytest
from trackmodel_fakes import golden_track, synthetic_track, valid_track_dict

from pitwall.screens.track_map import build_projection
from pitwall.trackmodel import data, place
from pitwall.trackmodel.data import TrackModel, parse_track
from pitwall.trackmodel.place import MapPoint, draw_points, point_at
from pitwall.trackmodel.shipped import load_shipped

TRACKMODEL = Path(__file__).resolve().parents[1] / "src" / "pitwall" / "trackmodel"


def _square() -> TrackModel:
    """The square outline of 100 units a side, with a lap of 800 m. One unit of outline is 2 m."""
    return parse_track(valid_track_dict())


@pytest.mark.parametrize(
    ("distance", "expected"),
    [
        (0, (0, 0)),
        (200, (100, 0)),
        (100, (50, 0)),
        (400, (100, 100)),
        (600, (0, 100)),
        (700, (0, 50)),
        (50, (25, 0)),
    ],
)
def test_point_at_follows_the_square_outline(distance, expected):
    point = point_at(_square(), distance)

    assert isinstance(point, MapPoint)
    assert (point.x, point.y) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("distance", "same_as"), [(800, 0), (1600, 0), (-800, 0), (900, 100), (-100, 700), (1e9 * 800, 0)]
)
def test_point_at_wraps_modulo_the_lap(distance, same_as):
    track = _square()

    wrapped, plain = point_at(track, distance), point_at(track, same_as)

    assert (wrapped.x, wrapped.y) == pytest.approx((plain.x, plain.y))


def _independent_point(track: TrackModel, distance_m: float) -> tuple[float, float]:
    """A second walk over the closed outline, with the cumulative lengths built first."""
    closed = [*track.outline, track.outline[0]]
    lengths = [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in pairwise(closed)]
    target = (distance_m % track.lap_length_m) / track.lap_length_m * sum(lengths)
    for index, length in enumerate(lengths):
        if target <= length:
            a, b = closed[index], closed[index + 1]
            share = target / length
            return a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share
        target -= length
    raise AssertionError(target)


def test_point_at_matches_an_independent_walk_on_the_shipped_outline():
    track = golden_track()
    distances = [line.distance_m for line in track.lines] + [0.0, 1.0, 1234.5, 5280.9]

    for distance in distances:
        point = point_at(track, distance)
        assert (point.x, point.y) == pytest.approx(_independent_point(track, distance), abs=1e-6)


def test_point_at_skips_a_zero_length_segment():
    obj = valid_track_dict() | {"outline": [[0, 0], [100, 0], [100, 0], [100, 100], [0, 100], [0, 0]]}
    track = parse_track(obj)

    point = point_at(track, 300)

    assert (point.x, point.y) == pytest.approx((100, 50))


def test_point_at_rejects_a_non_finite_distance():
    for distance in (math.nan, math.inf, -math.inf):
        with pytest.raises(ValueError, match="distance"):
            point_at(_square(), distance)


def _gaps(points: tuple[MapPoint, ...]) -> list[float]:
    closed = [*points, points[0]]
    return [math.hypot(b.x - a.x, b.y - a.y) for a, b in pairwise(closed)]


def test_draw_points_keep_every_vertex_and_cap_the_gap():
    uneven = valid_track_dict() | {"outline": [[0, 0], [1000, 0], [1000, 3], [10, 5], [0, 1]]}
    for obj in (valid_track_dict(), uneven):
        track = parse_track(obj)
        points = draw_points(track)
        closed_length = sum(
            math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in pairwise([*track.outline, track.outline[0]])
        )
        limit = closed_length / 1000

        positions = [points.index(MapPoint(*vertex)) for vertex in track.outline]
        assert positions == sorted(positions)
        assert positions[0] == 0
        assert len(points) <= len(track.outline) + 1000
        assert max(_gaps(points)) <= limit * (1 + 1e-9)


def test_draw_points_keep_the_bound_for_a_subnormal_outline():
    tiny = 1e-321
    track = parse_track(valid_track_dict() | {"outline": [[tiny, 0], [0, tiny], [-tiny, 0], [0, -tiny]]})

    points = draw_points(track)

    assert len(points) <= len(track.outline) + data.DRAW_POINT_BUDGET


def test_draw_points_of_a_square_are_the_250_points_of_each_side():
    points = draw_points(_square())

    assert len(points) == 1000
    assert (points[0].x, points[0].y) == (0, 0)
    assert (points[250].x, points[250].y) == (100, 0)
    assert (points[1].x, points[1].y) == pytest.approx((0.4, 0))


@pytest.mark.parametrize("source", ["golden", "shipped"])
def test_draw_points_of_the_shipped_track_leave_no_hole(source):
    track = golden_track() if source == "golden" else load_shipped(70)
    assert isinstance(track, TrackModel)

    points = draw_points(track)
    scale = build_projection(points).scale

    assert len(points) == 1179
    assert max(_gaps(points)) * scale < 0.5
    assert max(_gaps(tuple(MapPoint(x, y) for x, y in track.outline))) * scale > 6


def _imports_of(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(("." * node.level) + (node.module or ""))
    return names


def test_trackmodel_imports_only_the_standard_library():
    files = sorted(TRACKMODEL.glob("*.py"))
    foreign = {
        f"{path.name}: {name}"
        for path in files
        for name in _imports_of(path)
        if name.split(".")[0] not in sys.stdlib_module_names and not name.startswith("pitwall.trackmodel")
    }

    assert {path.name for path in files} >= {"__init__.py", "data.py", "estimate.py", "place.py"}
    assert foreign == set()


def test_the_outline_check_and_the_draw_step_use_one_budget():
    assert place.DRAW_POINT_BUDGET is data.DRAW_POINT_BUDGET


SMALLEST_OUTLINE = [[0, 0], [1e-321, 0], [0, 1e-321]]


def _models_that_exist() -> list[TrackModel]:
    shipped = load_shipped(70)
    assert isinstance(shipped, TrackModel)
    smallest = parse_track(valid_track_dict() | {"outline": SMALLEST_OUTLINE})
    return [shipped, golden_track(), synthetic_track(), smallest]


@pytest.mark.parametrize("index", range(4), ids=["shipped", "golden", "synthetic", "smallest-outline"])
def test_each_model_that_can_exist_can_be_drawn(index):
    track = _models_that_exist()[index]

    points = draw_points(track)
    placed = [point_at(track, distance) for distance in (0.0, 1.0, track.lap_length_m / 2, track.lap_length_m - 1e-9)]

    assert len(points) >= len(track.outline)
    assert len(placed) == 4
