from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

import rich.text

from pitwall.screens.cells import plain_text

MAP_GRID_WIDTH = 56
MAP_GRID_HEIGHT = 32
MARKER_GLYPH = "●"

# U+28xx Braille bit maps indexed by relative dot position (dx in [0, 1], dy in [0, 3]).
BIT_MAP = {
    (0, 0): 0x01,
    (0, 1): 0x02,
    (0, 2): 0x04,
    (1, 0): 0x08,
    (1, 1): 0x10,
    (1, 2): 0x20,
    (0, 3): 0x40,
    (1, 3): 0x80,
}


class LocationPoint(Protocol):
    """Protocol for location coordinate objects."""

    x: float
    y: float


@dataclass(frozen=True)
class MapProjection:
    """Calculated projection parameters for mapping track coordinates to screen coordinates."""

    x_min: float
    x_max: float
    y_min: float
    y_max: float
    scale: float
    offset_x: float
    offset_y: float
    rows: int = MAP_GRID_HEIGHT

    def dot_for(self, x: float, y: float) -> tuple[int, int]:
        """Map track coordinates (x, y) to a dot grid cell (col, row)."""
        # Invariant: Maps floating point F1 coordinates to integer dot grid.
        # Banker's rounding via round() is used to minimize coordinate drift.
        dot_col = round((x - self.x_min) * self.scale + self.offset_x)
        dot_row = round((self.y_max - y) * self.scale + self.offset_y)
        return dot_col, dot_row


def dot_for(proj: MapProjection, x: float, y: float) -> tuple[int, int]:
    """Map track coordinates (x, y) to a dot grid cell (col, row) using projection."""
    return proj.dot_for(x, y)


def build_projection(points: Sequence[LocationPoint], rows: int = MAP_GRID_HEIGHT) -> MapProjection:
    """Build MapProjection bounding box and scale over all points, for a map with this number of rows."""
    # Safety Check: empty list is a ValueError.
    if not points:
        raise ValueError("Cannot build projection from empty points list")  # noqa: TRY003 - the message names the empty input

    x_values = [p.x for p in points]
    y_values = [p.y for p in points]
    x_min, x_max = min(x_values), max(x_values)
    y_min, y_max = min(y_values), max(y_values)

    span_x = x_max - x_min
    span_y = y_max - y_min

    # Unit: dots. The dots of the grid count from 0, with 56 * 2 across and 4 for each row down.
    last_dot_down = rows * 4.0 - 1.0
    # Invariant: both directions have one scale, so the circuit keeps its shape at each height.
    # Guard: prevent division by zero for degenerate single-point lists.
    scale = min(111.0 / max(span_x, 1.0), last_dot_down / max(span_y, 1.0))
    offset_x = (111.0 - span_x * scale) / 2.0
    offset_y = (last_dot_down - span_y * scale) / 2.0

    return MapProjection(
        x_min=float(x_min),
        x_max=float(x_max),
        y_min=float(y_min),
        y_max=float(y_max),
        scale=scale,
        offset_x=offset_x,
        offset_y=offset_y,
        rows=rows,
    )


def build_outline(points: Sequence[LocationPoint], proj: MapProjection) -> tuple[str, ...]:
    """Generate the static track outline character grid using Braille characters."""
    # Loop Bound: bounded by proj.rows (at most 32 in the map pane) and MAP_GRID_WIDTH (56 columns).
    # Space complexity: one integer cell bit mask for each cell of the map.
    grid = [[0 for _ in range(MAP_GRID_WIDTH)] for _ in range(proj.rows)]

    # Loop Bound: bounded by len(points) (a recording of a full race has 502,194 points).
    # Invariant: x and y coordinates map to grid cells within [0, 55] and [0, proj.rows - 1].
    for p in points:
        dot_col, dot_row = proj.dot_for(p.x, p.y)
        col = dot_col // 2
        row = dot_row // 4
        dx = dot_col % 2
        dy = dot_row % 4
        if 0 <= col < MAP_GRID_WIDTH and 0 <= row < proj.rows:
            grid[row][col] |= BIT_MAP[(dx, dy)]

    # Loop Bound: the rows of the map x 56 columns (proj.rows x MAP_GRID_WIDTH).
    return tuple("".join(chr(0x2800 + cell) for cell in row) for row in grid)


def marker_cells(
    markers: Mapping[int, LocationPoint],
    proj: MapProjection,
) -> dict[tuple[int, int], int]:
    """Map cell coordinates (row, col) to the owning driver_number, handling collisions."""
    cells = {}
    for driver_number in sorted(markers.keys()):
        pt = markers[driver_number]
        dot_col, dot_row = proj.dot_for(pt.x, pt.y)
        col = dot_col // 2
        row = dot_row // 4
        if 0 <= col < MAP_GRID_WIDTH and 0 <= row < proj.rows:
            cells[(row, col)] = driver_number
    return cells


def overlay_markers(
    outline: tuple[str, ...],
    markers: Mapping[int, LocationPoint],
    proj: MapProjection,
) -> str:
    """Overlay active driver position markers U+25CF on top of the track outline."""
    grid = [list(line) for line in outline]
    cells = marker_cells(markers, proj)
    for row, col in cells:
        grid[row][col] = MARKER_GLYPH
    return "\n".join("".join(row) for row in grid)


def render_map(
    outline: tuple[str, ...],
    markers: Mapping[int, LocationPoint],
    proj: MapProjection,
    styles: Mapping[int, str],
) -> rich.text.Text:
    """Render track map with active driver position markers, returning a styled rich.text.Text."""
    plain_overlay = overlay_markers(outline, markers, proj)
    text = plain_text(plain_overlay)
    cells = marker_cells(markers, proj)
    for (row, col), driver_number in cells.items():
        style = styles.get(driver_number, "")
        if style:
            offset = row * 57 + col
            text.stylize(style, offset, offset + 1)
    return text


class TrackMap:
    """The map of one circuit. It draws the complete circuit at each height that a pane asks for."""

    def __init__(self, points: Sequence[LocationPoint]) -> None:
        # Each place one time, because a place sets the same dot each time. The recording of a full race has 502,194
        # points at 86,490 places. A new height takes about 70 ms with the places and 240 ms with all points.
        self._places = tuple({(p.x, p.y): p for p in points}.values())
        # The projection and the outline of each height that the map had, so a tick does not build them again.
        # Bound: one entry for each height, and the map pane has at most MAP_GRID_HEIGHT rows for the map.
        self._fits: dict[int, tuple[MapProjection, tuple[str, ...]]] = {}

    def draw(self, rows: int, markers: Mapping[int, LocationPoint], styles: Mapping[int, str]) -> rich.text.Text:
        """Return the map with this number of rows, and with the markers on the circuit."""
        if rows not in self._fits:
            projection = build_projection(self._places, rows)
            self._fits[rows] = (projection, build_outline(self._places, projection))
        projection, outline = self._fits[rows]
        return render_map(outline, markers, projection, styles)
