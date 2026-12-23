#!/usr/bin/env python3
"""Derive live timing view and colour literals from the committed excerpt — STDLIB-ONLY.

F11-clean: no pitwall imports. Re-implements projection, folding, views, and styles.
"""

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NamedTuple

REPO_ROOT = Path(__file__).resolve().parent.parent
EXCERPT_DIR = REPO_ROOT / "src/pitwall/demo_data/1285_11291_excerpt"

# D5 VIEWS config
VIEWS = [
    {"key": "all", "label": "all", "lo": None, "hi": None},
    {"key": "lead", "label": "lead fight", "lo": 1, "hi": 5},
    {"key": "podium", "label": "podium fight", "lo": 1, "hi": 4},
    {"key": "points", "label": "points fight", "lo": 8, "hi": 12},
]

EXPECTED_COLOURS = {
    1: "F47600",
    3: "4781D7",
    5: "F50537",
    6: "4781D7",
    10: "00A1E8",
    11: "909090",
    12: "00D7B6",
    14: "229971",
    16: "ED1131",
    18: "229971",
    23: "1868DB",
    27: "F50537",
    30: "6C98FF",
    31: "9C9FA2",
    41: "6C98FF",
    43: "00A1E8",
    44: "ED1131",
    55: "1868DB",
    63: "00D7B6",
    77: "909090",
    81: "F47600",
    87: "9C9FA2",
}

MAP_GRID_WIDTH = 56
MAP_GRID_HEIGHT = 32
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


# Pinned expected values (SPEC literals): comparison side only.
EXPECTED_OUTLINE = (
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠙⡄⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠘⡄⡇⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢧⠹⡄⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠀⢳⡀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠀⠀⢳⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠀⠀⠈⢧⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡇⠀⠀⠀⠈⣆⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢠⠃⠀⠀⠀⠀⠸⡄⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡸⠀⠀⠀⠀⠀⠀⢳⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢠⠇⠀⠀⠀⠀⠀⠀⠘⡆⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢀⡴⠚⠁⠀⠀⠀⠀⠀⠀⠀⠀⢣⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠸⡄⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡏⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢧⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠁⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠸⡀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⣇⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡇⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⡀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡇⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⣇⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢣⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡇⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠡⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⣇⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠸⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠈⠓⠒⠲⡄⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠈⣿⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⣹⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⡇⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡇⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⣿⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢳⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⡆⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠈⢧⡀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⣧⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠙⠢⡄⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⡄⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠙⢦⠀⠀⠀⠀⠀⠀⠀⠀⢸⡃⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡇⠀⠀⠀⠀⠀⠀⠀⢸⢁⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠳⣄⠀⠀⠀⠀⠀⠀⢸⠈⡀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠈⠳⢄⡀⠀⠀⠀⠸⣄⡢⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠉⠒⠤⢄⣀⣀⡟⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
)
# A terminal with 24 rows has 19 rows for the map. The header, the status line, two borders and the footer take 5.
EXPECTED_LOW_MAP_T0 = (
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀●●⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀●⣆⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡇⠸⡄⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡇⠀⠹⡀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢠●⠀⠀●⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀●⠀⠀⠀⠘⡆⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⣰⠋⠁⠀⠀⠀⠀⢳⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⡇⠀⠀⠀⠀⠀⠀⠘⡆⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀●⠁⠀⠀⠀⠀⠀⠀⠀●⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠀⠀⠀⠀⠀⠀⠀⠀⠸⡄⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠀⠀⠀⠀⠀⠀⠀⠀⠀⢧⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠘⡄⠀⠀⠀⠀⠀⠀⠀⠀⡾⡀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠳●⣄⠀⠀⠀⠀⠀⠀⢳●⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠀⠀⠀⠀⠀⠀⠘●⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⡀⠀⠀⠀⠀⠀⠀●⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠓⢤⡀⠀⠀⠀⠀⠘⡇⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠱⡄⠀⠀⠀⠀●⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀●⣀⠀⠀⠀⡏⠄⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠈⠓●⣄⣙⡇⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
)
EXPECTED_CELLS_T0 = {
    (0, 22): 11,
    (1, 24): 23,
    (2, 23): 63,
    (3, 23): 12,
    (7, 22): 81,
    (8, 22): 3,
    (8, 29): 27,
    (9, 22): 44,
    (13, 17): 16,
    (13, 32): 31,
    (14, 17): 6,
    (14, 32): 55,
    (21, 20): 18,
    (21, 34): 41,
    (23, 35): 77,
    (25, 36): 1,
    (27, 36): 87,
    (28, 36): 10,
    (29, 28): 43,
    (31, 33): 30,
}
EXPECTED_CELLS_END = {
    (0, 22): 5,
    (0, 23): 1,
    (0, 24): 27,
    (1, 24): 23,
    (5, 23): 63,
    (6, 23): 12,
    (7, 28): 55,
    (10, 19): 44,
    (10, 20): 3,
    (12, 18): 81,
    (15, 32): 77,
    (16, 17): 31,
    (18, 17): 16,
    (19, 17): 6,
    (20, 33): 87,
    (21, 34): 41,
    (22, 34): 10,
    (27, 26): 11,
    (30, 30): 18,
    (30, 38): 30,
    (31, 34): 43,
}
EXPECTED_VIEW_CELLS_T0 = {
    "all": [
        (0, 22),
        (1, 24),
        (2, 23),
        (3, 23),
        (7, 22),
        (8, 22),
        (8, 29),
        (9, 22),
        (13, 17),
        (13, 32),
        (14, 17),
        (14, 32),
        (21, 20),
        (21, 34),
        (23, 35),
        (25, 36),
        (27, 36),
        (28, 36),
        (29, 28),
        (31, 33),
    ],
    "lead": [(2, 23), (3, 23), (8, 22), (9, 22), (13, 17)],
    "podium": [(2, 23), (3, 23), (8, 22), (9, 22)],
    "points": [(14, 32), (25, 36), (27, 36), (28, 36), (31, 33)],
}
EXPECTED_SPAN_OFFSETS_T0 = {
    "all": [
        22,
        81,
        137,
        194,
        421,
        478,
        485,
        535,
        758,
        773,
        815,
        830,
        1217,
        1231,
        1346,
        1461,
        1575,
        1632,
        1681,
        1800,
    ],
    "lead": [137, 194, 478, 535, 758],
    "podium": [137, 194, 478, 535],
    "points": [830, 1461, 1575, 1632, 1800],
}


def _parse_ts(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


def _load(name: str) -> list | dict:
    return json.loads((EXCERPT_DIR / f"{name}.json").read_text(encoding="utf-8"))


def style_for_team_colour(colour: str | None) -> str:
    if colour and re.fullmatch(r"[0-9a-fA-F]{6}", colour):
        return f"#{colour}"
    return ""


def get_driver_styles(drivers: list) -> dict:
    styles = {}
    for d in drivers:
        styles[d["driver_number"]] = style_for_team_colour(d.get("team_colour"))
    return styles


def format_interval(val: float | str | None) -> str:
    if val is None:
        return "—"
    if isinstance(val, (int, float)):
        if float(val) == 0.0:
            return "—"
        return f"+{val:.3f}"
    return str(val)


def format_lap_time(val: float | None) -> str:
    if val is None:
        return "—"
    if val >= 60.0:
        m = int(val // 60)
        s = val % 60
        return f"{m}:{s:06.3f}"
    return f"{val:.3f}"


def tyre_for(driver_number: int, current_lap: int | None, stints: list) -> str:
    if current_lap is None:
        return "—"
    driver_stints = [s for s in stints if s.get("driver_number") == driver_number]
    if not driver_stints:
        return "—"
    matching_stints = [s for s in driver_stints if s["lap_start"] <= current_lap <= s["lap_end"]]
    if matching_stints:
        best_stint = max(matching_stints, key=lambda s: s["lap_start"])
    else:
        older_stints = [s for s in driver_stints if s["lap_start"] <= current_lap]
        if older_stints:
            best_stint = max(older_stints, key=lambda s: s["lap_start"])
        else:
            return "—"
    if not best_stint.get("compound"):
        return "—"
    return best_stint["compound"][0].upper()


def merge_raw_events() -> list[tuple]:
    keyed = []

    def add(records: list[dict], kind_idx: int, kind: str, ts_field: str) -> None:
        for seq, r in enumerate(records):
            ts_raw = r.get(ts_field)
            if ts_raw is None:
                continue
            ts = _parse_ts(ts_raw)
            drv = r.get("driver_number")
            drv = -1 if drv is None else drv
            keyed.append(((ts, kind_idx, drv, seq), kind, r))
            if kind == "lap_started" and r.get("lap_duration") is not None:
                comp_ts = ts + timedelta(seconds=r["lap_duration"])
                keyed.append((((comp_ts), 3, drv, seq), "lap_completed", r))

    add(_load("position"), 0, "position", "date")
    add(_load("intervals"), 1, "interval", "date")
    add(_load("laps"), 2, "lap_started", "date_start")
    add(_load("pit"), 4, "pit", "date")
    add(_load("race_control"), 5, "race_control", "date")
    keyed.sort(key=lambda x: x[0])
    return [(key[0], kind, r) for key, kind, r in keyed]


def fold_events(events: list) -> tuple[dict, dict, dict, dict]:
    positions = {}
    intervals = {}
    last_laps = {}
    current_laps = {}
    for _ts, kind, payload in events:
        drv_num = payload.get("driver_number")
        if drv_num is None:
            continue
        if kind == "position":
            positions[drv_num] = payload["position"]
        elif kind == "interval":
            intervals[drv_num] = (payload.get("interval"), payload.get("gap_to_leader"))
        elif kind == "lap_started":
            current_laps[drv_num] = payload["lap_number"]
        elif kind == "lap_completed":
            last_laps[drv_num] = payload.get("lap_duration")
    return positions, intervals, last_laps, current_laps


def build_view_rows(
    state: tuple[dict, dict, dict, dict],
    drivers: list[dict],
    stints: list[dict],
    view: dict,
    styles: dict,
) -> list:
    positions, intervals, last_laps, current_laps = state
    rows = []
    for driver in drivers:
        drv_num = driver["driver_number"]
        pos_val = positions.get(drv_num)
        admitted = True if view["key"] == "all" else pos_val is not None and view["lo"] <= pos_val <= view["hi"]
        if not admitted:
            continue
        _int_val, _gap_val = intervals.get(drv_num, (None, None))
        last_laps.get(drv_num)
        current_lap = current_laps.get(drv_num)
        tyre = tyre_for(drv_num, current_lap, stints)
        pos_str = str(pos_val) if pos_val is not None else "—"
        drv_str = driver["name_acronym"]
        style = styles.get(drv_num, "")
        rows.append((pos_val, drv_num, (pos_str, drv_str, style, tyre)))
    rows.sort(key=lambda x: (x[0] is None, x[0], x[1]))
    return [x[2] for x in rows]


class _Projection(NamedTuple):
    """Bounding box of all multi-driver points, the dot scale and the centring offsets."""

    x_min: float
    x_max: float
    y_min: float
    y_max: float
    scale: float
    offset_x: float
    offset_y: float

    def dot_for(self, x: float, y: float) -> tuple[int, int]:
        dot_col = round((x - self.x_min) * self.scale + self.offset_x)
        dot_row = round((self.y_max - y) * self.scale + self.offset_y)
        return dot_col, dot_row


def _check_colour_table(styles: dict) -> bool:
    """Compare the team colour of each driver with EXPECTED_COLOURS."""
    if all(styles.get(d_num) == f"#{colour}" for d_num, colour in EXPECTED_COLOURS.items()):
        print("--- AC-2 Colour Table Verified ---")
        return True
    print("  [FAIL] AC-2 colour table mismatch!")
    return False


def _check_location_all_facts(loc_all: list) -> bool:
    """Check the record count, the driver count and the time order of location_all."""
    distinct_drivers = {r["driver_number"] for r in loc_all}
    keys = [(_parse_ts(r["date"]), r["driver_number"]) for r in loc_all]
    in_order = all(keys[i] <= keys[i + 1] for i in range(len(keys) - 1))
    if len(loc_all) == 3300 and len(distinct_drivers) >= 18 and in_order:
        print("--- AC-1c location_all Facts Verified ---")
        return True
    print("  [FAIL] AC-1c location_all facts mismatch!")
    return False


def _derive_projection(loc_all: list, rows: int = MAP_GRID_HEIGHT) -> _Projection:
    # Compute projection bounds for all multi-driver points
    x_vals = [r["x"] for r in loc_all]
    y_vals = [r["y"] for r in loc_all]
    x_min, x_max = min(x_vals), max(x_vals)
    y_min, y_max = min(y_vals), max(y_vals)
    span_x = x_max - x_min
    span_y = y_max - y_min
    # A map row is 4 dots high, so 32 rows give the dots 0 to 127.
    last_dot = rows * 4 - 1
    scale = min(111.0 / max(span_x, 1.0), last_dot / max(span_y, 1.0))
    offset_x = (111.0 - span_x * scale) / 2.0
    offset_y = (last_dot - span_y * scale) / 2.0
    return _Projection(x_min, x_max, y_min, y_max, scale, offset_x, offset_y)


def _print_projection(proj: _Projection) -> None:
    print("--- AC-7 Multi-Driver Projection Literals ---")
    print(f"  x_min: {proj.x_min}, x_max: {proj.x_max}")
    print(f"  y_min: {proj.y_min}, y_max: {proj.y_max}")
    print(f"  scale: {proj.scale:.6f}, offset_x: {proj.offset_x:.6f}, offset_y: {proj.offset_y:.6f}")


def _build_outline(loc_all: list, proj: _Projection, rows: int = MAP_GRID_HEIGHT) -> list[str]:
    grid = [[0 for _ in range(MAP_GRID_WIDTH)] for _ in range(rows)]
    for r in loc_all:
        dot_col, dot_row = proj.dot_for(r["x"], r["y"])
        col = dot_col // 2
        row = dot_row // 4
        dx = dot_col % 2
        dy = dot_row % 4
        if 0 <= col < MAP_GRID_WIDTH and 0 <= row < rows:
            grid[row][col] |= BIT_MAP[(dx, dy)]
    outline = []
    for r_idx in range(rows):
        row_chars = []
        for c_idx in range(MAP_GRID_WIDTH):
            row_chars.append(chr(0x2800 + grid[r_idx][c_idx]))
        outline.append("".join(row_chars))
    return outline


def _get_markers(loc_all: list, playhead: datetime) -> dict:
    latest = {}
    for r in loc_all:
        dt = _parse_ts(r["date"])
        if dt <= playhead:
            latest[r["driver_number"]] = r
    return latest


def _get_marker_cells(markers: dict, proj: _Projection, rows: int = MAP_GRID_HEIGHT) -> dict:
    cells = {}
    for d_num in sorted(markers.keys()):
        r = markers[d_num]
        dot_col, dot_row = proj.dot_for(r["x"], r["y"])
        col = dot_col // 2
        row = dot_row // 4
        if 0 <= col < MAP_GRID_WIDTH and 0 <= row < rows:
            cells[(row, col)] = d_num
    return cells


def _check_low_map(loc_all: list, markers_t0: dict) -> bool:
    """Compare the map of a terminal with 24 rows, with the cars at tick 0, with EXPECTED_LOW_MAP_T0."""
    rows = len(EXPECTED_LOW_MAP_T0)
    proj = _derive_projection(loc_all, rows)
    grid = [list(line) for line in _build_outline(loc_all, proj, rows)]
    for row, col in _get_marker_cells(markers_t0, proj, rows):
        grid[row][col] = "●"
    low_map = tuple("".join(line) for line in grid)
    print("--- Map Of A Terminal With 24 Rows, Tick-0 ---")
    for line in low_map:
        print(f"  {line}")
    if low_map == EXPECTED_LOW_MAP_T0:
        return True
    print("  [FAIL] EXPECTED_LOW_MAP_T0 mismatch!")
    return False


def _print_marker_cells(title: str, cells: dict, styles: dict) -> None:
    print(f"--- AC-7 {title} Marker Cells & Styles ---")
    print(f"  Marker cells count: {len(cells)}")
    for cell, d_num in sorted(cells.items()):
        print(f"  {cell} -> Driver {d_num} -> Style {styles[d_num]}")


def _is_admitted(view: dict, pos_val: int | None) -> bool:
    return True if view["key"] == "all" else pos_val is not None and view["lo"] <= pos_val <= view["hi"]


def _derive_view_cells(markers: dict, positions: dict, drivers: list, proj: _Projection) -> tuple[dict, dict]:
    """Return the marker cells and the span offsets of each view at tick 0."""
    view_cells = {}
    view_offsets = {}
    for v in VIEWS:
        admitted = [d["driver_number"] for d in drivers if _is_admitted(v, positions.get(d["driver_number"]))]
        v_markers = {d: markers[d] for d in admitted if d in markers}
        v_cells = _get_marker_cells(v_markers, proj)
        view_cells[v["key"]] = sorted(v_cells.keys())
        view_offsets[v["key"]] = sorted([r * 57 + c for r, c in v_cells])
    return view_cells, view_offsets


def _print_timing_views(states: list, drivers: list, stints: list, styles: dict) -> None:
    print("--- AC-4c Timing Views ---")
    for state_name, state in states:
        print(f"  {state_name}:")
        for v in VIEWS:
            rows = build_view_rows(state, drivers, stints, v, styles)
            acronyms = [r[1] for r in rows]
            row_styles = [r[2] for r in rows]
            print(f"    View {v['key']}: Acronyms={acronyms}, Styles={row_styles}")


def _print_status_strings() -> None:
    print("--- AC-9 Suffixed Status Strings ---")
    base_t0 = "Replay ×60 · 20:30:00 UTC"  # noqa: RUF001 - the status line uses the multiplication sign
    base_end = "Replay finished · 20:32:30 UTC"
    for base in [base_t0, base_end]:
        for v in VIEWS:
            suffix = f" · view: {v['label']}" if v["key"] != "all" else ""
            print(f"  Status: {base}{suffix}")


def _check_expected(outline: list, cells_t0: dict, cells_end: dict, view_cells: dict, view_offsets: dict) -> bool:
    """Compare each derived table with its pinned copy. Print one line for each table that differs."""
    tables = [
        ("EXPECTED_OUTLINE", tuple(outline), EXPECTED_OUTLINE),
        ("EXPECTED_CELLS_T0", cells_t0, EXPECTED_CELLS_T0),
        ("EXPECTED_CELLS_END", cells_end, EXPECTED_CELLS_END),
        ("EXPECTED_VIEW_CELLS_T0", view_cells, EXPECTED_VIEW_CELLS_T0),
        ("EXPECTED_SPAN_OFFSETS_T0", view_offsets, EXPECTED_SPAN_OFFSETS_T0),
    ]
    differing = [name for name, derived, expected in tables if derived != expected]
    for name in differing:
        print(f"  [FAIL] {name} mismatch!")
    return not differing


def main() -> None:
    # No check is an `assert`: `python -O` removes each `assert`, and then a mismatch gives a success verdict.
    drivers = _load("drivers")
    styles = get_driver_styles(drivers)
    colours_ok = _check_colour_table(styles)
    loc_all = _load("location_all")
    facts_ok = _check_location_all_facts(loc_all)

    proj = _derive_projection(loc_all)
    _print_projection(proj)
    outline = _build_outline(loc_all, proj)
    print("--- AC-7 Outline Grid (20 lines) ---")
    for line in outline:
        print(f"  {line}")

    # Playheads 20:30:00 and 20:32:30
    t0 = datetime(2026, 5, 24, 20, 30, 0, tzinfo=UTC)
    t_end = datetime(2026, 5, 24, 20, 32, 30, tzinfo=UTC)
    markers_t0 = _get_markers(loc_all, t0)
    cells_t0 = _get_marker_cells(markers_t0, proj)
    _print_marker_cells("Tick-0", cells_t0, styles)
    cells_end = _get_marker_cells(_get_markers(loc_all, t_end), proj)
    _print_marker_cells("Final", cells_end, styles)

    events = merge_raw_events()
    state_t0 = fold_events([e for e in events if e[0] <= t0])
    view_cells, view_offsets = _derive_view_cells(markers_t0, state_t0[0], drivers, proj)
    tables_ok = _check_expected(outline, cells_t0, cells_end, view_cells, view_offsets)
    low_map_ok = _check_low_map(loc_all, markers_t0)

    state_end = fold_events(events)
    _print_timing_views([("Tick-0", state_t0), ("End-State", state_end)], drivers, _load("stints"), styles)
    _print_status_strings()
    # Each check ran, so one failure hides no other. The exit code carries the verdict.
    ok = colours_ok and facts_ok and tables_ok and low_map_ok
    print("MATCH VERDICT: SUCCESS" if ok else "MATCH VERDICT: FAILED")
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
