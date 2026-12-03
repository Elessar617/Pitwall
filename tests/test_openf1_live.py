"""Behavior tests for the live OpenF1 screen: the happy path, the module imports and the view colours."""

import ast
import json
import re
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from conftest import no_wait, wrap_transport
from live_timing_fakes import SleepGate, build_live_handler
from textual.widgets import DataTable, Static

from pitwall.app import PitwallApp
from pitwall.config import AppConfig

# We import the new components. They don't exist yet, so this will fail to import,
# which is perfect for RED phase.

# Expected grid from SPEC-09
EXPECTED_GRID = [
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
]


# Tower rows from SPEC-08 AC-7
EXPECTED_TOWER_ROWS = [
    ("1", "RUS", "—", "—", "1:16.545", "S"),
    ("2", "ANT", "+0.506", "+0.506", "1:16.531", "S"),
    ("3", "VER", "+5.048", "+5.491", "1:16.088", "S"),
    ("4", "HAM", "+0.826", "+6.317", "1:16.068", "S"),
    ("5", "LEC", "+6.480", "+12.792", "1:16.553", "S"),
    ("6", "HAD", "+0.645", "+13.437", "1:16.499", "S"),
    ("7", "COL", "—", "+32.599", "1:17.292", "M"),
    ("8", "LAW", "+4.920", "+37.318", "1:17.801", "M"),
    ("9", "GAS", "+8.545", "+45.310", "1:17.569", "M"),
    ("10", "BEA", "+1.860", "+47.152", "1:18.120", "S"),
    ("11", "SAI", "+12.608", "+59.528", "1:17.544", "M"),
    ("12", "ALO", "+2.315", "+61.828", "1:20.409", "S"),
    ("13", "OCO", "+0.409", "+62.237", "1:38.391", "M"),
    ("14", "NOR", "+2.521", "+64.706", "1:23.114", "M"),
    ("15", "HUL", "+0.364", "+65.070", "1:19.039", "S"),
    ("16", "BOR", "+5.412", "+70.038", "1:17.752", "S"),
    ("17", "PIA", "+13.730", "+1 LAP", "1:17.308", "M"),
    ("18", "PER", "+12.148", "+1 LAP", "1:24.198", "M"),
    ("19", "STR", "+7.365", "+1 LAP", "1:22.036", "S"),
    ("20", "BOT", "+28.684", "+1 LAP", "1:19.225", "M"),
    ("21", "ALB", "—", "—", "—", "S"),
    ("22", "LIN", "—", "—", "—", "M"),
]


_LIVE_URLS = [
    "https://api.openf1.org/v1/sessions?session_key=latest",
    "https://api.openf1.org/v1/drivers?session_key=11291",
    "https://api.openf1.org/v1/stints?session_key=11291",
    "https://api.openf1.org/v1/position?session_key=11291",
    "https://api.openf1.org/v1/intervals?session_key=11291",
    "https://api.openf1.org/v1/laps?session_key=11291",
    "https://api.openf1.org/v1/pit?session_key=11291",
    "https://api.openf1.org/v1/race_control?session_key=11291",
    "https://api.openf1.org/v1/location?session_key=11291&date%3E2026-05-24T20:28:00",
    "https://api.openf1.org/v1/position?session_key=11291&date%3E2026-05-24T20:30:34",
    "https://api.openf1.org/v1/intervals?session_key=11291&date%3E2026-05-24T20:30:58",
    "https://api.openf1.org/v1/laps?session_key=11291&date%3E2026-05-24T20:26:52",
    "https://api.openf1.org/v1/pit?session_key=11291&date%3E2026-05-24T20:30:46",
    "https://api.openf1.org/v1/race_control?session_key=11291&date%3E2026-05-24T20:30:45",
    "https://api.openf1.org/v1/location?session_key=11291&date%3E2026-05-24T20:32:28",
]


async def _check_the_first_tick(pilot, gate, status_widget, table_widget, map_widget):
    """Release tick 0 and check the tower, the map and its caption."""
    # (b) Release tick 0
    gate.release()
    for _ in range(100):
        if len(gate.history) >= 2:
            break
        await pilot.pause()
    else:
        raise AssertionError("Worker did not reach second sleep")  # noqa: TRY003 - the message names the sleep gate the worker missed

    assert str(status_widget.content) == "Live · data to 20:32:29 UTC"
    assert table_widget.display is True
    assert table_widget.row_count == 22

    # Tower rows match end-state replay rows
    actual_rows = [[str(c) for c in table_widget.get_row_at(i)] for i in range(22)]
    assert actual_rows == [list(r) for r in EXPECTED_TOWER_ROWS]

    # Map visible and outline built
    assert map_widget.display is True
    grid_tick0 = list(EXPECTED_GRID)
    row_0 = grid_tick0[0]
    # marker at (24,0) cell (row 0, col 24)
    grid_tick0[0] = row_0[:24] + "●" + row_0[25:]
    expected_str_tick0 = "\n".join(grid_tick0)
    assert str(map_widget.content) == expected_str_tick0

    # Dimensions check and caption
    assert map_widget.region.width == 58
    assert map_widget.region.height == 34
    assert table_widget.region.width == 48
    assert map_widget.border_subtitle == "Montreal · 20:32:29 UTC"
    return expected_str_tick0


async def _check_the_quiet_second_tick(pilot, gate, status_widget, table_widget, map_widget, expected_str_tick0):
    """Release tick 1 (all 404) and check that the screen stays the same."""
    # (c) Release tick 1 (all-404)
    gate.release()
    for _ in range(100):
        if len(gate.history) >= 3:
            break
        await pilot.pause()
    else:
        raise AssertionError("Worker did not reach third sleep")  # noqa: TRY003 - the message names the sleep gate the worker missed

    assert str(status_widget.content) == "Live · data to 20:32:29 UTC"
    assert table_widget.display is True
    assert map_widget.display is True
    assert str(map_widget.content) == expected_str_tick0
    assert map_widget.border_subtitle == "Montreal · 20:32:29 UTC"


@pytest.mark.asyncio
async def test_live_happy_path_stepped(injected_store, excerpt_dir):
    """AC-9: Live screen happy path (gate-stepped, deterministic)."""
    _conn, _client, store, _requests = injected_store
    gate = SleepGate()
    recorded_requests = []

    # wrap_transport
    handler = build_live_handler(excerpt_dir, recorded_requests)
    transport = wrap_transport(handler)

    test_clock = datetime(2026, 5, 24, 20, 33, 0, tzinfo=UTC)

    app = PitwallApp(
        config=AppConfig(season=2026, live=True),
        store=store,
        replay_sleep=gate.sleep,
        now=lambda: test_clock,
    )
    # Inject the transport seam
    app.openf1_transport, app.openf1_sleep = transport, no_wait

    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()

            # Press 'l' to mount LiveTimingScreen
            await pilot.press("l")
            await pilot.pause()

            # Wait for worker to reach sleep (connecting or waiting for data)
            for _ in range(100):
                if len(gate.history) >= 1:
                    break
                await pilot.pause()
            else:
                raise AssertionError("Worker did not reach first sleep")  # noqa: TRY003 - the message names the sleep gate the worker missed

            # (a) Gate closed (post-discovery, pre-tick-0)
            status_widget = app.screen.query_one("#live-status", Static)
            assert str(status_widget.content) == "Live: Race — waiting for data…"
            table_widget = app.screen.query_one("#live-table", DataTable)
            map_widget = app.screen.query_one("#live-map", Static)
            assert table_widget.display is False
            assert map_widget.display is False
            assert map_widget.border_subtitle == ""

            expected_str_tick0 = await _check_the_first_tick(pilot, gate, status_widget, table_widget, map_widget)

            await _check_the_quiet_second_tick(pilot, gate, status_widget, table_widget, map_widget, expected_str_tick0)

            # (e) Pinned 15-URL request log
            expected_urls = _LIVE_URLS
            actual_urls = [str(r.url) for r in recorded_requests]
            assert actual_urls == expected_urls
    finally:
        for _ in range(10):
            gate.release()


def test_ac11_live_timing_imports_hoisted():
    """AC-11a: LiveTimingScreen function-local track_map imports hoisted."""

    pattern = re.compile(r"^\s+(import|from)\s")
    repo_root = Path(__file__).resolve().parent.parent
    file_path = repo_root / "src" / "pitwall" / "screens" / "live_timing.py"
    matches = []
    with open(file_path, encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            if pattern.match(line):
                matches.append((line_no, line.strip()))

    assert not matches, f"Found indented imports in live_timing.py: {matches}"


def test_ac11_track_map_no_any():
    """AC-11b: track_map.py has zero Any usages."""

    repo_root = Path(__file__).resolve().parent.parent
    file_path = repo_root / "src" / "pitwall" / "screens" / "track_map.py"
    with open(file_path, encoding="utf-8") as f:
        content = f.read()

    matches = re.findall(r"\bAny\b", content)
    assert len(matches) == 0, f"Found {len(matches)} occurrences of 'Any' in track_map.py"


def test_ac11_init_map_signature():
    """AC-11b: _init_map's signature is fully typed with no bare list or Any."""

    repo_root = Path(__file__).resolve().parent.parent
    file_path = repo_root / "src" / "pitwall" / "screens" / "live_timing.py"
    with open(file_path, encoding="utf-8") as f:
        tree = ast.parse(f.read())

    class InitMapFinder(ast.NodeVisitor):
        def __init__(self):
            self.node = None

        def visit_FunctionDef(self, node):
            if node.name == "_init_map":
                self.node = node
            self.generic_visit(node)

    finder = InitMapFinder()
    finder.visit(tree)

    assert finder.node is not None, "Could not find _init_map function in live_timing.py"

    args = finder.node.args
    assert len(args.args) >= 2, "Expected self and location_points arguments"
    loc_points_arg = args.args[1]
    assert loc_points_arg.arg == "location_points"

    annotation = loc_points_arg.annotation
    assert annotation is not None, "location_points has no type annotation"

    annotation_src = ast.unparse(annotation)
    assert annotation_src != "list", "location_points should not be a bare list"
    assert "Any" not in annotation_src, "location_points signature should not contain Any"

    returns = finder.node.returns
    assert returns is not None, "_init_map has no return type annotation"
    returns_src = ast.unparse(returns)
    assert "Any" not in returns_src, "_init_map return type should not contain Any"


def _make_custom_handler(excerpt_dir, recorded_requests):
    """Build a mock server that serves the excerpt, with team colours for driver 1 and not for driver 3."""

    # Custom drivers JSON with team_colours
    async def custom_handler(request: httpx.Request) -> httpx.Response:
        recorded_requests.append(request)
        url_str = str(request.url)

        if "sessions" in url_str:
            mock_session = [
                {
                    "session_key": 11291,
                    "meeting_key": 1285,
                    "session_name": "Race",
                    "session_type": "Race",
                    "date_start": "2026-05-24T19:00:00+00:00",
                    "date_end": "2026-05-24T21:00:00+00:00",
                    "circuit_short_name": "Montreal",
                }
            ]
            return httpx.Response(200, json=mock_session)

        if "drivers" in url_str:
            # Serve custom drivers list
            # Driver 1 has team_colour, Driver 3 does not
            filepath = excerpt_dir / "drivers.json"
            with open(filepath, encoding="utf-8") as f:
                data = json.load(f)
            for d in data:
                if d["driver_number"] == 1:
                    d["team_colour"] = "F47600"
                elif d["driver_number"] == 3:
                    d["team_colour"] = None  # Without team colour
            return httpx.Response(200, json=data)

        mapping = {
            "stints": "stints.json",
            "position": "position.json",
            "intervals": "intervals.json",
            "laps": "laps.json",
            "pit": "pit.json",
            "race_control": "race_control.json",
            "location": "location.json",
        }

        for key, filename in mapping.items():
            if key in url_str:
                filepath = excerpt_dir / filename
                with open(filepath, encoding="utf-8") as f:
                    data = json.load(f)
                return httpx.Response(200, json=data)

        return httpx.Response(404, json={"error": "not found"})

    return custom_handler


async def _check_the_pre_data_and_first_tick(pilot, app, gate):
    """Open the live screen, check the pre-data status and release tick 0."""
    await pilot.press("l")
    await pilot.pause()

    # Wait for first sleep (waiting for data)
    for _ in range(100):
        if len(gate.history) >= 1:
            break
        await pilot.pause()

    # Pre-data live status should NOT have the view suffix
    status_widget = app.screen.query_one("#live-status", Static)
    assert str(status_widget.content) == "Live: Race — waiting for data…"

    # Try cycling view - should be no-op when pre-data
    await pilot.press("v")
    await pilot.pause()
    assert str(status_widget.content) == "Live: Race — waiting for data…"

    # Release tick 0
    gate.release()

    # Wait for second sleep (data received)
    for _ in range(100):
        if len(gate.history) >= 2:
            break
        await pilot.pause()

    assert str(status_widget.content) == "Live · data to 20:32:29 UTC"
    return status_widget


def _check_the_driver_styles(app):
    """Check that driver 1 has its team colour and driver 3 has no style."""
    table_widget = app.screen.query_one("#live-table", DataTable)

    # Find rows for driver 1 (NOR) and driver 3 (VER)
    nor_row_idx = None
    ver_row_idx = None
    for idx in range(table_widget.row_count):
        row = table_widget.get_row_at(idx)
        if str(row[1]) == "NOR":
            nor_row_idx = idx
        elif str(row[1]) == "VER":
            ver_row_idx = idx

    assert nor_row_idx is not None
    assert ver_row_idx is not None

    nor_drv_cell = table_widget.get_row_at(nor_row_idx)[1]
    ver_drv_cell = table_widget.get_row_at(ver_row_idx)[1]

    # Driver 1 has team_colour style, Driver 3 has fallback empty style
    assert str(nor_drv_cell.style) == "#F47600"
    assert ver_drv_cell.style == "" or str(ver_drv_cell.style) == ""
    return table_widget


async def _check_the_view_suffix(pilot, status_widget, table_widget):
    """Cycle the view and check the status suffix and the row counts."""
    # Press v -> cycle to lead fight
    await pilot.press("v")
    await pilot.pause()

    # Suffix appended to status line
    assert str(status_widget.content) == "Live · data to 20:32:29 UTC · view: lead fight"
    assert table_widget.row_count == 5

    # Cycle back to all (v, v, v)
    await pilot.press("v")  # lead -> podium
    await pilot.pause()
    await pilot.press("v")  # podium -> points
    await pilot.pause()
    await pilot.press("v")  # points -> all
    await pilot.pause()

    # Status is restored to the exact pre-existing string without suffix
    assert str(status_widget.content) == "Live · data to 20:32:29 UTC"
    assert table_widget.row_count == 22


@pytest.mark.asyncio
async def test_live_view_colours(injected_store, excerpt_dir):
    """AC-10a: Live styled rows including a driver without team_colour, suffix to status, cycling back."""
    _conn, _client, store, _requests = injected_store
    gate = SleepGate()
    recorded_requests = []

    custom_handler = _make_custom_handler(excerpt_dir, recorded_requests)
    transport = wrap_transport(custom_handler)
    test_clock = datetime(2026, 5, 24, 20, 33, 0, tzinfo=UTC)

    app = PitwallApp(
        config=AppConfig(season=2026, live=True),
        store=store,
        replay_sleep=gate.sleep,
        now=lambda: test_clock,
    )
    app.openf1_transport, app.openf1_sleep = transport, no_wait

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()

            status_widget = await _check_the_pre_data_and_first_tick(pilot, app, gate)

            table_widget = _check_the_driver_styles(app)

            await _check_the_view_suffix(pilot, status_widget, table_widget)
    finally:
        for _ in range(10):
            gate.release()
