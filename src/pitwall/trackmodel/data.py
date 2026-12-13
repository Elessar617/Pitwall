"""The data of one circuit, the checks of a data object, and the loader of a data file. Standard library only."""

import json
import math
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any

SCHEMA = 1
MAX_FILE_BYTES = 262_144
MAX_CIRCUIT_KEY = 99_999
# The draw points cut the closed outline into pieces of at most 1/DRAW_POINT_BUDGET of its length.
# The outline check and `draw_points` divide by this one value, so a step that is zero fails the check and not the draw.
DRAW_POINT_BUDGET = 1_000
MAX_LAP_M = 100_000.0
MAX_SECTORS = 8
MAX_SECTOR_LINES = 64
MAX_LINES = 128
MIN_OUTLINE_POINTS = 3
MAX_OUTLINE_POINTS = 5_000
MAX_COORDINATE = 10_000_000.0

_TOP_KEYS = frozenset({"schema", "circuit_key", "lap_length_m", "layout", "outline", "lines"})
_LINE_KEYS = frozenset({"id", "distance_m", "reference_s"})


_BAD_FIELD = "track data: {field} is not valid"
_TOP_LEVEL = "the top level"
_BAD_FILE = "track data: the file cannot be read or is too large or is not JSON"
_BAD_REQUEST_KEY = "track data: the requested circuit key is not an int"
_KEY_DIFFERS = "track data: the circuit key of the file differs from the request"


class TrackDataError(ValueError):
    """A data object or a data file is not valid. The message is a fixed text and holds no content of the input."""


@dataclass(frozen=True)
class TrackLine:
    """One timing line: its id in the lap, its distance in meters from the first outline point, its reference time."""

    id: int
    distance_m: float
    reference_s: float | None

    def __post_init__(self) -> None:
        """Refuse a field of the wrong type (an int id that is not a bool, an int or float distance, and a reference that
        is None, an int or a float), so each line that exists has a hash. Raise TrackDataError with the field name.
        The checks of the values (ranges and order) stay in `parse_track`.
        """
        if type(self.id) is not int:
            raise _bad("id")
        if not _is_real(self.distance_m):
            raise _bad("distance_m")
        if self.reference_s is not None and not _is_real(self.reference_s):
            raise _bad("reference_s")


@dataclass(frozen=True)
class TrackModel:
    """One circuit. The outline is in the units of the source (OpenF1). The lap and the line distances are in meters."""

    key: int
    lap_length_m: float
    layout: tuple[int, ...]
    outline: tuple[tuple[float, float], ...]
    lines: tuple[TrackLine, ...]

    def __post_init__(self) -> None:
        """Refuse a field of the wrong type, an outline that `draw_points` or `point_at` cannot draw, and a lap length
        that `point_at` cannot divide by. Raise TrackDataError with the field name.

        The key is an int that is not a bool. The fields become tuples first (the layout, the outline, each point
        and the lines), so the checked data is the stored data, a later change to a list of the caller changes
        nothing, and `hash(model)` works. Then each container is a tuple, each layout item is an int that is not a
        bool, and each line is a TrackLine. The checks of the line values (ranges, order and finite numbers) are not
        here: `parse_track`, the only builder of a model in `src/`, runs them.
        """
        if type(self.key) is not int:
            raise _bad("key")
        self._store_tuples()
        field = "outline"
        try:
            _check_outline(self.outline)
            field = "lap_length_m"
            _lap_length(self.lap_length_m)
            field = "layout"
            _check_item_types(self.layout, int)
            field = "lines"
            _check_item_types(self.lines, TrackLine)
        except ValueError:
            failed = True
        else:
            failed = False
        if failed:
            raise _bad(field)

    def _store_tuples(self) -> None:
        outline = _tuple_of(self.outline)
        if isinstance(outline, tuple):
            outline = tuple(_tuple_of(point) for point in outline)
        # A frozen dataclass needs object.__setattr__ here. The values are stored once, before any check or use.
        object.__setattr__(self, "layout", _tuple_of(self.layout))
        object.__setattr__(self, "outline", outline)
        object.__setattr__(self, "lines", _tuple_of(self.lines))


def _tuple_of(value: Any) -> Any:
    """Return a list or a tuple as a tuple. Any other value stays as it is, and the check refuses it."""
    return tuple(value) if isinstance(value, list | tuple) else value


def _is_real(value: Any) -> bool:
    """True for an int or a float (not a bool). The value itself is not checked."""
    return type(value) in (int, float)


def _check_item_types(raw: Any, item_type: type) -> None:
    """Raise ValueError unless `raw` is a tuple whose items all have exactly `item_type` (a bool is no int)."""
    if type(raw) is not tuple or any(type(item) is not item_type for item in raw):
        raise ValueError


def _bad(field: str) -> TrackDataError:
    return TrackDataError(_BAD_FIELD.format(field=field))


def _number(value: Any) -> float | None:
    """Return a finite int or float as a float. Return None for a bool, any other type, nan, inf and an int over float range."""
    if type(value) not in (int, float):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _int_in(value: Any, low: int, high: int) -> int:
    """Return value when it is an int (not a bool) from low to high. Raise ValueError otherwise."""
    if type(value) is not int or not low <= value <= high:
        raise ValueError
    return value


def _check_layout(raw: Any) -> tuple[int, ...]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_SECTORS:
        raise ValueError
    layout = tuple(_int_in(item, 1, MAX_SECTOR_LINES) for item in raw)
    if sum(layout) > MAX_LINES:
        raise ValueError
    return layout


def _check_point(raw: Any) -> tuple[float, float]:
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        raise ValueError
    x, y = _number(raw[0]), _number(raw[1])
    if x is None or y is None or abs(x) > MAX_COORDINATE or abs(y) > MAX_COORDINATE:
        raise ValueError
    return x, y


def _closed_length(points: tuple[tuple[float, float], ...]) -> float:
    # Bound: one pass over at most MAX_OUTLINE_POINTS points, and the last point joins the first.
    return sum(math.hypot(x1 - x0, y1 - y0) for (x0, y0), (x1, y1) in pairwise((*points, points[0])))


def _check_outline(raw: Any) -> tuple[tuple[float, float], ...]:
    """Return the points of an outline (a list or a tuple of pairs), or raise ValueError when `draw_points` cannot draw it."""
    if not isinstance(raw, (list, tuple)) or not MIN_OUTLINE_POINTS <= len(raw) <= MAX_OUTLINE_POINTS:
        raise ValueError
    points = tuple(_check_point(item) for item in raw)
    if not _closed_length(points) / DRAW_POINT_BUDGET > 0:
        raise ValueError
    return points


def _check_line(raw: Any, lap_m: float, layout_sum: int) -> TrackLine:
    if not isinstance(raw, dict) or set(raw) != _LINE_KEYS:
        raise ValueError
    line_id = _int_in(raw["id"], 0, layout_sum - 1)
    distance = _number(raw["distance_m"])
    if distance is None or not 0 <= distance < lap_m:
        raise ValueError
    reference = raw["reference_s"]
    if reference is None:
        return TrackLine(line_id, distance, None)
    seconds = _number(reference)
    if seconds is None or not seconds > 0:
        raise ValueError
    return TrackLine(line_id, distance, seconds)


def _check_lines(raw: Any, lap_m: float, layout_sum: int) -> tuple[TrackLine, ...]:
    if not isinstance(raw, list) or not 2 <= len(raw) <= MAX_LINES:
        raise ValueError
    lines = tuple(_check_line(item, lap_m, layout_sum) for item in raw)
    if any(a.id >= b.id for a, b in pairwise(lines)):
        raise ValueError
    return lines


def _lap_length(raw: Any) -> float:
    lap = _number(raw)
    if lap is None or not 0 < lap <= MAX_LAP_M:
        raise ValueError
    return lap


def parse_track(obj: Any) -> TrackModel:
    """Return the TrackModel of a data object, or raise TrackDataError for any shape that the check table refuses.

    The message names the field and nothing of the value. The raise is outside the except block, so the error
    holds no context.
    """
    if not isinstance(obj, dict) or set(obj) != _TOP_KEYS:
        raise _bad(_TOP_LEVEL)
    field = "schema"
    try:
        _int_in(obj["schema"], SCHEMA, SCHEMA)
        field = "circuit_key"
        key = _int_in(obj["circuit_key"], 1, MAX_CIRCUIT_KEY)
        field = "lap_length_m"
        lap = _lap_length(obj["lap_length_m"])
        field = "layout"
        layout = _check_layout(obj["layout"])
        field = "outline"
        outline = _check_outline(obj["outline"])
        field = "lines"
        lines = _check_lines(obj["lines"], lap, sum(layout))
    except ValueError:
        failed = True
    else:
        failed = False
    if failed:
        raise _bad(field)
    return TrackModel(key, lap, layout, outline, lines)


def _read_object(path: Path) -> Any:
    """Return the JSON value of a file of at most MAX_FILE_BYTES bytes, or raise TrackDataError with a fixed text.

    The read asks for one byte more than the cap, so a larger file is refused without a full read.
    ValueError covers bytes that are not UTF-8 and text that is not JSON. RecursionError covers nesting that is too deep.
    """
    failed = False
    value: Any = None
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES:
            failed = True
        else:
            value = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        failed = True
    if failed:
        raise TrackDataError(_BAD_FILE)
    return value


def load_track_file(path: Path, key: int) -> TrackModel:
    """Return the TrackModel of a data file, or raise TrackDataError.

    The error covers a missing file, a directory, bytes that are not UTF-8, text that is not JSON, text that nests too
    deep, a file over MAX_FILE_BYTES, a bad shape, and a circuit key that differs from `key`. The message holds no
    file content and no path.
    """
    if type(key) is not int:
        raise TrackDataError(_BAD_REQUEST_KEY)
    model = parse_track(_read_object(path))
    if model.key != key:
        raise TrackDataError(_KEY_DIFFERS)
    return model
