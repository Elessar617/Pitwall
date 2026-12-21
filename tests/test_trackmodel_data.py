"""The track data type and its checked loader (SPEC 24, criteria 1 to 3)."""

import dataclasses
import io
import json
import math
from collections import deque
from pathlib import Path
from typing import Any

import pytest
from deep_json import OPEN_LIST
from trackmodel_fakes import valid_track_dict

from pitwall.trackmodel.data import (
    MAX_COORDINATE,
    MAX_FILE_BYTES,
    TrackDataError,
    TrackLine,
    TrackModel,
    load_track_file,
    parse_track,
)
from pitwall.trackmodel.place import DRAW_POINT_BUDGET, draw_points

MARKER = "SECRET-MARKER-TEXT"


def test_parse_track_reads_a_valid_object():
    model = parse_track(valid_track_dict())

    assert isinstance(model, TrackModel)
    assert (model.key, model.lap_length_m, model.layout) == (70, 800.0, (2, 2))
    assert model.outline == ((0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0))
    assert all(type(x) is float and type(y) is float for x, y in model.outline)
    assert type(model.lap_length_m) is float
    assert model.lines == (TrackLine(0, 100.0, None), TrackLine(1, 300.5, 2.0), TrackLine(3, 700.25, 1.5))
    assert type(model.lines[1].reference_s) is float
    assert type(model.layout) is tuple
    with pytest.raises(dataclasses.FrozenInstanceError):
        model.key = 71  # ty: ignore[invalid-assignment] - the test proves that the dataclass is frozen
    with pytest.raises(dataclasses.FrozenInstanceError):
        model.lines[0].distance_m = 1.0  # ty: ignore[invalid-assignment] - the test proves that the dataclass is frozen


@pytest.mark.parametrize("tip", [5e-324, 1e-322])
def test_parse_track_refuses_a_denormal_outline(tip):
    obj = valid_track_dict()
    obj["outline"] = [[0, 0], [tip, 0], [0, tip]]

    with pytest.raises(TrackDataError) as caught:
        parse_track(obj)

    assert str(caught.value) == "track data: outline is not valid"


def test_a_tiny_outline_that_is_accepted_draws_without_error():
    obj = valid_track_dict()
    obj["outline"] = [[0, 0], [1e-310, 0], [0, 1e-310]]

    points = draw_points(parse_track(obj))

    assert 3 <= len(points) <= DRAW_POINT_BUDGET + 1


def test_parse_track_accepts_the_limits():
    obj = valid_track_dict()
    obj |= {"circuit_key": 99_999, "lap_length_m": 100_000, "layout": [64, 64]}
    obj["outline"] = [[float(i), float((i * 7) % 13)] for i in range(5_000)]
    obj["lines"] = [{"id": i, "distance_m": float(i), "reference_s": 1e-9} for i in range(128)]

    model = parse_track(obj)

    assert (model.key, len(model.outline), len(model.lines), sum(model.layout)) == (99_999, 5_000, 128, 128)
    small = valid_track_dict() | {"circuit_key": 1, "layout": [1] * 8}
    small["lines"] = [{"id": 0, "distance_m": 0, "reference_s": None}, {"id": 7, "distance_m": 799.9, "reference_s": 3}]
    assert parse_track(small).layout == (1,) * 8
    far = valid_track_dict()
    far["outline"] = [[-10_000_000, 10_000_000], [10_000_000, 0], [0, -10_000_000]]
    assert len(parse_track(far).outline) == 3


def _with(**changes: Any) -> dict[str, Any]:
    return valid_track_dict() | changes


def _without(key: str) -> dict[str, Any]:
    obj = valid_track_dict()
    del obj[key]
    return obj


def _line(**changes: Any) -> dict[str, Any]:
    return _with(lines=[{"id": 0, "distance_m": 10, "reference_s": None} | changes, valid_track_dict()["lines"][2]])


def _lines(*items: tuple[Any, Any, Any]) -> dict[str, Any]:
    return _with(lines=[{"id": i, "distance_m": d, "reference_s": r} for i, d, r in items])


def _points(count: int) -> list[list[float]]:
    return [[float(i % 90), float(i // 90)] for i in range(count)]


BAD_SHAPES = {
    "not-a-dict-list": [],
    "not-a-dict-none": None,
    "not-a-dict-str": "x",
    "unknown-top-key": _with(extra=1),
    **{f"missing-{name}": _without(name) for name in valid_track_dict()},
    "schema-2": _with(schema=2),
    "schema-true": _with(schema=True),
    "schema-str": _with(schema="1"),
    "schema-float": _with(schema=1.0),
    "key-0": _with(circuit_key=0),
    "key-100000": _with(circuit_key=100_000),
    "key-true": _with(circuit_key=True),
    "key-str": _with(circuit_key="70"),
    "key-float": _with(circuit_key=70.0),
    "lap-0": _with(lap_length_m=0),
    "lap-minus-1": _with(lap_length_m=-1),
    "lap-nan": _with(lap_length_m=math.nan),
    "lap-inf": _with(lap_length_m=math.inf),
    "lap-true": _with(lap_length_m=True),
    "lap-over-cap": _with(lap_length_m=100_000.1),
    "lap-str": _with(lap_length_m="5281"),
    "lap-huge-int": _with(lap_length_m=10**400),
    "layout-empty": _with(layout=[]),
    "layout-has-0": _with(layout=[2, 0]),
    "layout-has-65": _with(layout=[65]),
    "layout-9-sectors": _with(layout=[1] * 9),
    "layout-sum-129": _with(layout=[64, 64, 1]),
    "layout-has-true": _with(layout=[True, 2]),
    "layout-not-a-list": _with(layout="2,2"),
    "layout-has-float": _with(layout=[2.0, 2]),
    "outline-2-points": _with(outline=[[0, 0], [1, 1]]),
    "outline-5001-points": _with(outline=_points(5_001)),
    "outline-triple": _with(outline=[[0, 0, 0], [1, 0], [1, 1]]),
    "outline-bool": _with(outline=[[0, 0], [True, 0], [1, 1]]),
    "outline-nan": _with(outline=[[0, 0], [math.nan, 0], [1, 1]]),
    "outline-over-cap": _with(outline=[[0, 0], [10_000_001, 0], [1, 1]]),
    "outline-all-equal": _with(outline=[[5, 5], [5, 5], [5, 5]]),
    "outline-not-a-list": _with(outline="abc"),
    "outline-point-is-a-str": _with(outline=["ab", [1, 0], [1, 1]]),
    "outline-huge-int": _with(outline=[[0, 0], [10**400, 0], [1, 1]]),
    "lines-empty": _with(lines=[]),
    "lines-one": _lines((0, 10, None)),
    "lines-equal-ids": _lines((0, 10, None), (0, 20, None)),
    "lines-falling-ids": _lines((1, 10, None), (0, 20, None)),
    "lines-id-at-layout-sum": _lines((0, 10, None), (4, 20, None)),
    "lines-id-true": _lines((False, 10, None), (True, 20, None)),
    "lines-id-negative": _lines((-1, 10, None), (0, 20, None)),
    "lines-id-float": _lines((0.0, 10, None), (1, 20, None)),
    "lines-distance-negative": _line(distance_m=-0.1),
    "lines-distance-at-lap": _line(distance_m=800),
    "lines-distance-nan": _line(distance_m=math.nan),
    "lines-distance-bool": _line(distance_m=True),
    "lines-reference-0": _line(reference_s=0),
    "lines-reference-negative": _line(reference_s=-1),
    "lines-reference-nan": _line(reference_s=math.nan),
    "lines-reference-str": _line(reference_s="2"),
    "lines-reference-bool": _line(reference_s=True),
    "lines-unknown-line-key": _line(extra=1),
    "lines-missing-line-key": _with(lines=[{"id": 0, "distance_m": 1}, {"id": 1, "distance_m": 2, "reference_s": 1}]),
    "lines-line-is-not-a-dict": _with(lines=[[0, 1, 2], {"id": 1, "distance_m": 2, "reference_s": 1}]),
    "lines-not-a-list": _with(lines="ab"),
    "lines-129": _with(layout=[64, 64], lines=[{"id": i, "distance_m": 1, "reference_s": None} for i in range(129)]),
}


@pytest.mark.parametrize("obj", BAD_SHAPES.values(), ids=BAD_SHAPES.keys())
def test_parse_track_rejects_each_bad_shape(obj):
    with pytest.raises(TrackDataError):
        parse_track(obj)


def _write(tmp_path: Path, obj: Any) -> Path:
    path = tmp_path / "track.json"
    path.write_text(json.dumps(obj), encoding="utf-8")
    return path


def test_load_track_file_reads_a_valid_file(tmp_path):
    model = load_track_file(_write(tmp_path, valid_track_dict()), 70)

    assert model == parse_track(valid_track_dict())


def _deep_json(tmp_path: Path) -> Path:
    path = tmp_path / "deep.json"
    path.write_text(OPEN_LIST, encoding="utf-8")
    # The loader refuses a larger file before the parser reads it.
    assert path.stat().st_size <= MAX_FILE_BYTES
    return path


def _bytes_file(tmp_path: Path, raw: bytes) -> Path:
    path = tmp_path / "raw.json"
    path.write_bytes(raw)
    return path


UNREADABLE_OR_INVALID = {
    "missing-file": lambda tmp_path: tmp_path / "absent.json",
    "directory": lambda tmp_path: tmp_path,
    "not-utf-8": lambda tmp_path: _bytes_file(tmp_path, b"\xff\xfe{}"),
    "not-json": lambda tmp_path: _bytes_file(tmp_path, b"{not json"),
    "nested-too-deep": _deep_json,
    "empty-file": lambda tmp_path: _bytes_file(tmp_path, b""),
    "over-the-cap": lambda tmp_path: _bytes_file(tmp_path, b" " * (MAX_FILE_BYTES + 1) + b"{}"),
    "invalid-shape": lambda tmp_path: _write(tmp_path, {"schema": 2}),
    "json-list": lambda tmp_path: _write(tmp_path, [1, 2]),
}


@pytest.mark.parametrize("make", UNREADABLE_OR_INVALID.values(), ids=UNREADABLE_OR_INVALID.keys())
def test_load_track_file_rejects_an_unreadable_or_invalid_file(tmp_path, make):
    with pytest.raises(TrackDataError):
        load_track_file(make(tmp_path), 70)


class _Spy(io.BytesIO):
    """A file object that records the size of each read. It holds far more bytes than the cap."""

    def __init__(self, sizes: list[int]) -> None:
        super().__init__(b" " * (MAX_FILE_BYTES * 4))
        self._sizes = sizes

    def read(self, size: int | None = -1) -> bytes:
        self._sizes.append(-1 if size is None else size)
        return super().read(size)


class _SpyPath:
    """A stand-in for a path: open() gives a spy over a file that is much larger than the cap."""

    def __init__(self) -> None:
        self.sizes: list[int] = []

    def open(self, mode: str) -> _Spy:
        assert mode == "rb"
        return _Spy(self.sizes)


def test_load_track_file_reads_at_most_the_size_cap():
    spy = _SpyPath()

    with pytest.raises(TrackDataError):
        load_track_file(spy, 70)  # ty: ignore[invalid-argument-type] - the spy has only the open() that the loader calls

    assert spy.sizes == [MAX_FILE_BYTES + 1]


def test_load_track_file_accepts_a_file_of_exactly_the_cap(tmp_path):
    body = json.dumps(valid_track_dict()).encode()
    path = _bytes_file(tmp_path, body + b" " * (MAX_FILE_BYTES - len(body)))

    assert load_track_file(path, 70).key == 70


def test_load_track_file_rejects_a_key_that_differs_from_the_request(tmp_path):
    path = _write(tmp_path, valid_track_dict())

    with pytest.raises(TrackDataError):
        load_track_file(path, 71)
    for bad_key in (True, "70", 70.0, None):
        with pytest.raises(TrackDataError):
            load_track_file(path, bad_key)  # ty: ignore[invalid-argument-type] - the test passes a hostile key on purpose


def test_track_data_errors_hold_no_file_content(tmp_path):
    bad = valid_track_dict() | {"schema": MARKER, MARKER: MARKER}
    files = [
        _write(tmp_path, bad),
        _bytes_file(tmp_path, MARKER.encode() + b"\xff"),
        _bytes_file(tmp_path, ("{" + MARKER).encode()),
        _write(tmp_path, valid_track_dict() | {"outline": [[MARKER, 1]] * 3}),
    ]
    for path in files:
        with pytest.raises(TrackDataError) as caught:
            load_track_file(path, 70)
        assert MARKER not in str(caught.value)
        assert MARKER not in repr(caught.value)
        assert caught.value.__cause__ is None
        assert caught.value.__context__ is None
        assert caught.value.__suppress_context__ is False
    with pytest.raises(TrackDataError) as caught:
        parse_track(bad)
    assert MARKER not in str(caught.value)
    # Message of a missing file holds no path either.
    with pytest.raises(TrackDataError) as missing:
        load_track_file(tmp_path / f"{MARKER}.json", 70)
    assert MARKER not in str(missing.value)


OUTLINE_ERROR = "track data: outline is not valid"
LAP_ERROR = "track data: lap_length_m is not valid"
BAD_OUTLINES = [
    pytest.param([[0, 0], [0, 0], [0, 0]], id="zero-closed-length"),
    pytest.param([], id="empty"),
    pytest.param([[0, 0], [1, 1]], id="two-points"),
    pytest.param([[0, 0], [math.nan, 0], [0, 100]], id="nan"),
    pytest.param([[0, 0], [math.inf, 0], [0, 100]], id="inf"),
    pytest.param([[0, 0], [MAX_COORDINATE * 2, 0], [0, 100]], id="over-the-coordinate-cap"),
]


def _model(outline: Any = None, lap: Any = 800.0) -> TrackModel:
    """Build a model by hand, as code outside parse_track does."""
    base = parse_track(valid_track_dict())
    shape = base.outline if outline is None else tuple(tuple(point) for point in outline)
    return TrackModel(base.key, lap, base.layout, shape, base.lines)


def test_a_track_model_with_a_zero_closed_length_is_refused():
    with pytest.raises(TrackDataError) as caught:
        _model([[0, 0], [0, 0], [0, 0]])

    assert str(caught.value) == OUTLINE_ERROR


@pytest.mark.parametrize("outline", [[], [[0, 0], [1, 1]]], ids=["empty", "two-points"])
def test_a_track_model_with_a_short_or_empty_outline_is_refused(outline):
    with pytest.raises(TrackDataError) as caught:
        _model(outline)

    assert str(caught.value) == OUTLINE_ERROR


@pytest.mark.parametrize("lap", [0, -1.0, math.nan, math.inf, True])
def test_a_track_model_with_a_bad_lap_length_is_refused(lap):
    with pytest.raises(TrackDataError) as caught:
        _model(lap=lap)

    assert str(caught.value) == LAP_ERROR


@pytest.mark.parametrize("coordinate", [math.nan, math.inf, MAX_COORDINATE * 2])
def test_a_track_model_with_a_non_finite_coordinate_is_refused(coordinate):
    with pytest.raises(TrackDataError) as caught:
        _model([[0, 0], [coordinate, 0], [0, 100]])

    assert str(caught.value) == OUTLINE_ERROR


@pytest.mark.parametrize("outline", BAD_OUTLINES)
def test_parse_track_and_the_model_give_the_same_error(outline):
    obj = valid_track_dict()
    obj["outline"] = outline

    with pytest.raises(TrackDataError) as from_parse:
        parse_track(obj)
    with pytest.raises(TrackDataError) as from_model:
        _model(outline)

    assert str(from_parse.value) == str(from_model.value) == OUTLINE_ERROR


def test_a_track_model_keeps_no_list():
    base = parse_track(valid_track_dict())
    layout = [2, 2]
    outline = [[0.0, 0.0], [100.0, 0.0], [100.0, 100.0], [0.0, 100.0]]
    lines = list(base.lines)

    model = TrackModel(base.key, base.lap_length_m, layout, outline, lines)  # ty: ignore[invalid-argument-type] - the test hands lists to the constructor on purpose
    layout.append(9)
    outline[0][0] = 5.0
    outline.clear()
    lines.clear()

    assert (type(model.layout), type(model.outline), type(model.lines)) == (tuple, tuple, tuple)
    assert all(type(point) is tuple for point in model.outline)
    assert model == base
    assert isinstance(hash(model), int)
    assert model.outline == ((0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0))


def replace_model(**changes: Any) -> TrackModel:
    return dataclasses.replace(parse_track(valid_track_dict()), **changes)


def replace_line(**changes: Any) -> TrackLine:
    return dataclasses.replace(TrackLine(1, 300.5, 2.0), **changes)


BAD_TYPES = {
    "deque_layout": (lambda: replace_model(layout=deque([2, 2])), "layout"),
    "list_in_layout": (lambda: replace_model(layout=([2], 2)), "layout"),
    "true_in_layout": (lambda: replace_model(layout=(True, 2)), "layout"),
    "text_in_layout": (lambda: replace_model(layout=("2", 2)), "layout"),
    "deque_outline": (lambda: replace_model(outline=deque([(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)])), "outline"),
    "set_point": (lambda: replace_model(outline=((0.0, 0.0), (1.0, 0.0), {1.0, 2.0})), "outline"),
    "dict_in_lines": (lambda: replace_model(lines=({"id": 0}, {"id": 1})), "lines"),
    "deque_lines": (lambda: replace_model(lines=deque(parse_track(valid_track_dict()).lines)), "lines"),
    "line_with_a_list_id": (lambda: replace_line(id=[1]), "id"),
    "line_with_a_true_id": (lambda: replace_line(id=True), "id"),
    "line_with_a_text_distance": (lambda: replace_line(distance_m="3"), "distance_m"),
    "line_with_a_bool_distance": (lambda: replace_line(distance_m=False), "distance_m"),
    "line_with_a_text_reference": (lambda: replace_line(reference_s="2"), "reference_s"),
    "line_with_a_list_reference": (lambda: replace_line(reference_s=[2.0]), "reference_s"),
}


@pytest.mark.parametrize(("build", "field"), BAD_TYPES.values(), ids=BAD_TYPES.keys())
def test_a_track_model_refuses_a_container_or_item_of_the_wrong_type(build, field):
    with pytest.raises(TrackDataError, match=field):
        build()


def test_every_track_model_and_line_that_exists_has_a_hash():
    ints = TrackLine(0, 100, 2)

    assert isinstance(hash(ints), int)
    assert isinstance(hash(TrackLine(0, 100.0, None)), int)
    assert isinstance(hash(parse_track(valid_track_dict())), int)
    assert replace_model(lines=(ints, TrackLine(1, 300, None))).lines[0] is ints


BAD_KEYS = {"list": [1], "dict": {"a": 1}, "text": "1", "none": None, "float": 1.0, "true": True}


@pytest.mark.parametrize("key", BAD_KEYS.values(), ids=BAD_KEYS.keys())
def test_a_track_model_refuses_a_key_that_is_not_an_int(key):
    with pytest.raises(TrackDataError, match="key"):
        replace_model(key=key)

    model = replace_model(key=7)
    assert model.key == 7
    assert isinstance(hash(model), int)
