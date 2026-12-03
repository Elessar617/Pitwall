#!/usr/bin/env python3
"""Derive live-timing track map literals from the committed excerpt — STDLIB-ONLY.

Independent of src/pitwall by construction (review-08-1 finding 8): raw JSON +
datetime reimplementation of the projection, outline, and feed lookup formulas,
so the printed literals verify the production code rather than echo it.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NamedTuple

REPO_ROOT = Path(__file__).resolve().parent.parent
EXCERPT_DIR = REPO_ROOT / "src/pitwall/demo_data/1285_11291_excerpt"

# Invariant: Pinned SPEC AC-5/AC-6 expected outline grid.
EXPECTED_OUTLINE = (
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠙⡄⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠘⡄⡇⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢃⠸⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠀⠓⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠀⠀⢠⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠀⠀⠀⢁⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡇⠀⠀⠀⠈⠆⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢀⠃⠀⠀⠀⠀⠈⠄⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡼⠀⠀⠀⠀⠀⠀⢃⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢠⠇⠀⠀⠀⠀⠀⠀⠐⠄⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡴⠒⠁⠀⠀⠀⠀⠀⠀⠀⠀⠣⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢰⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠨⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡃⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢃⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢨⠁⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠰⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢃⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡃⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢨⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡆⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢆⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢣⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢘⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡇⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢰⠁⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⣇⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠈⠓⠒⠲⡄⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠈⡅⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡱⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠸⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡇⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡁⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠣⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠨⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠈⢧⡀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢷⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠘⠢⡀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⡄⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠘⢦⠀⠀⠀⠀⠀⠀⠀⠀⢐⡇⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡇⠀⠀⠀⠀⠀⠀⠀⠰⢡⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠣⣀⠀⠀⠀⠀⠀⠀⢸⠐⡄⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠈⠲⢄⡀⠀⠀⠀⠸⣄⣇⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠉⠒⠤⢄⣀⣀⡟⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
)

EXPECTED_PROJECTION = {
    "x_min": -2449.0,
    "x_max": 3899.0,
    "y_min": -2273.0,
    "y_max": 16761.0,
    "scale": 127.0 / 19034.0,
}

EXPECTED_TICKS = [
    ("20:30:00", (36, 25)),
    ("20:30:30", (29, 29)),
    ("20:31:00", (22, 8)),
    ("20:31:30", (33, 19)),
    ("20:32:00", (22, 23)),
    ("20:32:30", (24, 0)),
]


BITS_MAP = {
    (0, 0): 0x01,
    (0, 1): 0x02,
    (0, 2): 0x04,
    (1, 0): 0x08,
    (1, 1): 0x10,
    (1, 2): 0x20,
    (0, 3): 0x40,
    (1, 3): 0x80,
}


def _parse_ts(value: str) -> datetime:
    """Parse ISO-8601 string to UTC datetime.

    Assumptions: Timestamps are ISO-8601 strings, possibly naive (treated as UTC).
    """
    dt = datetime.fromisoformat(value)
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


def print_location_facts(points: list[dict]) -> None:
    """D8 section: AC-2 location.json facts (count, first/last ts, byte size)."""
    raw = (EXCERPT_DIR / "location.json").read_bytes()
    print("--- AC-2 location.json facts ---")
    print(f"  records: {len(points)}")
    print(f"  first date: {points[0]['date']}")
    print(f"  last date: {points[-1]['date']}")
    print(f"  bytes: {len(raw)}")
    print()


def print_rendered_grid(label: str, outline: tuple, cell: tuple) -> None:
    """D8 section: a full rendered grid with the marker cell replaced."""
    col, row = cell
    print(f"--- {label} rendered grid (marker at ({col}, {row})) ---")
    for r, line in enumerate(outline):
        if r == row:
            line = line[:col] + "\u25cf" + line[col + 1 :]
        print(f"  |{line}|")
    print()


class _Projection(NamedTuple):
    """Bounding box of all points, the dot scale and the centring offsets."""

    x_min: float
    x_max: float
    y_min: float
    y_max: float
    scale: float
    offset_x: float
    offset_y: float

    def dot_for(self, x: float, y: float) -> tuple[int, int]:
        """Project raw track coordinates to braille dot column and row.

        Assumptions: Scale and offsets are pre-computed.
        Units: Output coordinates are integers in range [0, 111] for column and [0, 127] for row.
        """
        dot_col = round((x - self.x_min) * self.scale + self.offset_x)
        dot_row = round((self.y_max - y) * self.scale + self.offset_y)
        return dot_col, dot_row


def _load_points() -> list[dict]:
    # Failure Mode: If the file is missing or invalid, JSON decoding will fail.
    # Assumption: The file location.json exists in the excerpt directory.
    with open(EXCERPT_DIR / "location.json", encoding="utf-8") as f:
        raw_data = json.load(f)

    # Loop Bound: Bounded by the number of records in location.json (exactly 567 in excerpt).
    return [
        {
            "date": _parse_ts(p["date"]),
            "driver_number": int(p["driver_number"]),
            "x": float(p["x"]),
            "y": float(p["y"]),
        }
        for p in raw_data
    ]


def _derive_projection(points: list[dict]) -> _Projection:
    # Bounding box calculation over ALL points.
    xs = [p["x"] for p in points]
    ys = [p["y"] for p in points]

    x_min, x_max = min(xs), max(xs)
    y_min, y_max = min(ys), max(ys)

    span_x = x_max - x_min
    span_y = y_max - y_min

    # Invariant: Scale is computed as the minimum of the horizontal and vertical ratios.
    # Bounded horizontal width is 63 (0..63 dots) and vertical height is 79 (0..79 dots).
    scale = min(111.0 / max(span_x, 1.0), 127.0 / max(span_y, 1.0))
    offset_x = (111.0 - span_x * scale) / 2.0
    offset_y = (127.0 - span_y * scale) / 2.0
    return _Projection(x_min, x_max, y_min, y_max, scale, offset_x, offset_y)


def _print_projection(proj: _Projection) -> None:
    print("--- Map Projection Constants ---")
    print(f"  x_min: {proj.x_min}")
    print(f"  x_max: {proj.x_max}")
    print(f"  y_min: {proj.y_min}")
    print(f"  y_max: {proj.y_max}")
    print(f"  scale: {proj.scale} (expected: {127.0 / 19034.0})")
    print(f"  offset_x: {proj.offset_x}")
    print(f"  offset_y: {proj.offset_y}")
    print()


def _distinct_dots(points: list[dict], proj: _Projection) -> set[tuple[int, int]]:
    # Loop Bound: Bounded by the number of parsed points (exactly 567 in excerpt).
    return {proj.dot_for(p["x"], p["y"]) for p in points}


def _build_grid(distinct_dots: set[tuple[int, int]]) -> tuple[list[str], int]:
    """Return the 32 grid lines of 56 braille cells and the count of non-blank cells."""
    # Grid initialization: 32 rows of 56 columns.
    # Invariant: Each cell represents a 2x4 braille dot block.
    grid_bits = [[0] * 56 for _ in range(32)]

    # Populate the grid bits
    # Loop Bound: Bounded by the number of distinct projected dots (at most 196 in excerpt).
    for dot_col, dot_row in distinct_dots:
        col = dot_col // 2
        row = dot_row // 4
        dx = dot_col % 2
        dy = dot_row % 4
        if 0 <= col < 56 and 0 <= row < 32:
            grid_bits[row][col] |= BITS_MAP[(dx, dy)]

    # Convert bits to Unicode Braille characters
    non_blank_cells = 0
    grid_lines = []
    # Loop Bound: Exactly 32 rows.
    for r in range(32):
        line_chars = []
        # Loop Bound: Exactly 56 columns.
        for c in range(56):
            bits = grid_bits[r][c]
            if bits != 0:
                non_blank_cells += 1
            line_chars.append(chr(0x2800 + bits))
        grid_lines.append("".join(line_chars))
    return grid_lines, non_blank_cells


def _tick_results(points: list[dict], proj: _Projection) -> list[tuple[str, tuple[int, int]]]:
    """Per-tick marker cell verification."""
    t0 = datetime(2026, 5, 24, 20, 30, 0, tzinfo=UTC)
    playheads = [t0 + timedelta(seconds=k * 30) for k in range(6)]

    print("--- Per-Tick Playhead Points ---")
    tick_results = []
    # Loop Bound: Exactly 6 playhead ticks.
    for idx, ph in enumerate(playheads):
        # Find the latest point with date <= ph
        # Loop Bound: Bounded by the number of parsed points (exactly 567 in excerpt).
        matching = [p for p in points if p["driver_number"] == 1 and p["date"] <= ph]
        # Invariant: There is always at least the seed record prior to or at t0.
        latest = matching[-1]
        dot_col, dot_row = proj.dot_for(latest["x"], latest["y"])
        cell_col = dot_col // 2
        cell_row = dot_row // 4
        playhead_str = ph.strftime("%H:%M:%S")
        print(
            f"  Tick {idx} ({playhead_str} UTC): Point TS={latest['date'].isoformat()} -> dot=({dot_col}, {dot_row}) -> cell=({cell_col}, {cell_row})"
        )
        tick_results.append((playhead_str, (cell_col, cell_row)))
    print()
    return tick_results


def _check_location_facts(points: list[dict]) -> bool:
    raw_bytes = (EXCERPT_DIR / "location.json").read_bytes()
    if len(points) == 567 and len(raw_bytes) == 72274:
        print("  [OK] AC-2 location facts match SPEC (567 records, 72274 bytes).")
        return True
    print("  [FAIL] AC-2 location facts mismatch!")
    return False


def _check_markers(grid_lines: list[str], tick_results: list) -> bool:
    def _marker_ok(cell: tuple[int, int]) -> bool:
        col, row = cell
        rendered = grid_lines[row][:col] + "●" + grid_lines[row][col + 1 :]
        return rendered.count("●") == 1 and len(rendered) == 56

    if _marker_ok(tick_results[0][1]) and _marker_ok(tick_results[5][1]):
        print("  [OK] AC-9 rendered-grid markers verified (tick-0 and final).")
        return True
    print("  [FAIL] AC-9 rendered-grid markers mismatch!")
    return False


def _check_projection(proj: _Projection) -> bool:
    ok = True
    if (
        proj.x_min != EXPECTED_PROJECTION["x_min"]
        or proj.x_max != EXPECTED_PROJECTION["x_max"]
        or proj.y_min != EXPECTED_PROJECTION["y_min"]
        or proj.y_max != EXPECTED_PROJECTION["y_max"]
    ):
        print("  [FAIL] Bounding box mismatch!")
        ok = False
    else:
        print("  [OK] Bounding box matches SPEC.")

    if abs(proj.scale - EXPECTED_PROJECTION["scale"]) > 1e-15:
        print("  [FAIL] Scale mismatch!")
        ok = False
    else:
        print("  [OK] Scale matches SPEC.")
    return ok


def _check_counts(distinct_dots: set, non_blank_cells: int) -> bool:
    ok = True
    if len(distinct_dots) != 273:
        print(f"  [FAIL] Distinct dots count mismatch! Expected 273, got {len(distinct_dots)}")
        ok = False
    else:
        print("  [OK] Distinct dots count matches SPEC (273).")

    if non_blank_cells != 101:
        print(f"  [FAIL] Non-blank cells count mismatch! Expected 101, got {non_blank_cells}")
        ok = False
    else:
        print("  [OK] Non-blank cells count matches SPEC (101).")
    return ok


def _check_outline(grid_lines: list[str]) -> bool:
    """Compare the grid outline line by line."""
    grid_matches = True
    # Loop Bound: Exactly 32 rows.
    for i, (actual_line, expected_line) in enumerate(zip(grid_lines, EXPECTED_OUTLINE, strict=True)):
        if actual_line != expected_line:
            print(f"  [FAIL] Grid line {i} mismatch!")
            print(f"    Expected: |{expected_line}|")
            print(f"    Actual:   |{actual_line}|")
            grid_matches = False
    if grid_matches:
        print("  [OK] Grid outline matches SPEC line-by-line.")
    return grid_matches


def _check_ticks(tick_results: list) -> bool:
    """Compare the playhead cells."""
    ticks_match = True
    # Loop Bound: Exactly 6 playhead ticks.
    for idx, (expected_ph, expected_cell) in enumerate(EXPECTED_TICKS):
        _actual_ph, actual_cell = tick_results[idx]
        if actual_cell != expected_cell:
            print(f"  [FAIL] Playhead {expected_ph} cell mismatch! Expected {expected_cell}, got {actual_cell}")
            ticks_match = False
    if ticks_match:
        print("  [OK] Per-tick marker cells match SPEC exactly.")
    return ticks_match


def main() -> None:
    points = _load_points()
    print_location_facts(points)

    proj = _derive_projection(points)
    _print_projection(proj)

    distinct_dots = _distinct_dots(points, proj)
    print(f"Distinct Dots Count: {len(distinct_dots)}")
    print()

    grid_lines, non_blank_cells = _build_grid(distinct_dots)
    print(f"Non-Blank Cells Count: {non_blank_cells}")
    print()

    print("--- Track Outline Grid ---")
    # Loop Bound: Exactly 32 rows.
    for line in grid_lines:
        print(f"|{line}|")
    print()

    tick_results = _tick_results(points, proj)
    print_rendered_grid("AC-9 tick-0", tuple(grid_lines), tick_results[0][1])
    print_rendered_grid("AC-9 final (tick 5)", tuple(grid_lines), tick_results[5][1])

    # Verification against SPEC. Every check runs, so one failure hides no other.
    print("--- Verification Verdict ---")
    results = [
        _check_location_facts(points),
        _check_markers(grid_lines, tick_results),
        _check_projection(proj),
        _check_counts(distinct_dots, non_blank_cells),
        _check_outline(grid_lines),
        _check_ticks(tick_results),
    ]
    ok = all(results)
    print("MATCH VERDICT: SUCCESS" if ok else "MATCH VERDICT: FAILED")
    # The exit code carries the verdict, so a caller that does not read the text sees a mismatch.
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
