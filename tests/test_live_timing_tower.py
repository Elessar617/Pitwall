# ruff: noqa: RUF001 - the pinned screen literals contain ambiguous signs
"""Behavior tests for the live timing tower: a missing or corrupt location stream and tower colours."""

import shutil

import pytest
from conftest import notifications
from live_timing_fakes import SleepGate
from textual.widgets import DataTable, Static

from pitwall.app import PitwallApp
from pitwall.config import AppConfig


@pytest.mark.asyncio
async def test_tower_only_no_location(injected, excerpt_dir, tmp_path):
    """AC-10(a) tower-only back-compat (no location.json)."""
    _conn, _client, store, _requests = injected
    gate = SleepGate()

    for p in excerpt_dir.iterdir():
        if p.is_file() and p.name not in ("location.json", "location_all.json"):
            shutil.copy(p, tmp_path / p.name)

    app = PitwallApp(
        config=AppConfig(season=2026, replay_dir=str(tmp_path), replay_speed=60.0),
        store=store,
        replay_sleep=gate.sleep,
    )
    try:
        async with app.run_test(size=(80, 24)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.press("l")
            await pilot.pause()

            for _ in range(100):
                if len(gate.history) >= 1:
                    break
                await pilot.pause()
            else:
                raise AssertionError("Worker did not reach first sleep")  # noqa: TRY003 - the message names the sleep gate the worker missed

            status_widget = app.screen.query_one("#live-status", Static)
            table_widget = app.screen.query_one("#live-table", DataTable)
            map_widget = app.screen.query_one("#live-map", Static)

            assert table_widget.display is False
            assert map_widget.display is False

            gate.release()

            for _ in range(100):
                if len(gate.history) >= 2:
                    break
                await pilot.pause()

            assert str(status_widget.content) == "Replay ×60 · 20:30:00 UTC"
            assert table_widget.display is True
            assert map_widget.display is False
            assert table_widget.region.width == 80

            for _ in range(5):
                gate.release()

            await app.workers.wait_for_complete()
            await app.screen.workers.wait_for_complete()
            await pilot.pause()

            assert str(status_widget.content) == "Replay finished · 20:32:30 UTC"
            assert map_widget.display is False
    finally:
        for _ in range(10):
            gate.release()


@pytest.mark.asyncio
async def test_corrupt_location_error(injected, excerpt_dir, tmp_path):
    """AC-10(b) invalid location.json."""
    _conn, _client, store, _requests = injected

    for p in excerpt_dir.iterdir():
        if p.is_file():
            shutil.copy(p, tmp_path / p.name)
    with open(tmp_path / "location_all.json", "w", encoding="utf-8") as f:
        f.write("{invalid json")

    app = PitwallApp(
        config=AppConfig(season=2026, replay_dir=str(tmp_path)),
        store=store,
    )
    async with app.run_test(size=(80, 24)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.press("l")
        await app.screen.workers.wait_for_complete()
        await pilot.pause()

        status_widget = app.screen.query_one("#live-status", Static)
        assert str(status_widget.content) == "Replay unavailable — failed to load replay data."
        table_widget = app.screen.query_one("#live-table", DataTable)
        map_widget = app.screen.query_one("#live-map", Static)
        assert table_widget.display is False
        assert map_widget.display is False

        # Exactly one error notification
        errors = [n.message for n in notifications(app) if n.severity == "error"]
        assert len(errors) == 1


@pytest.mark.asyncio
async def test_empty_location_tower_only(injected, excerpt_dir, tmp_path):
    """AC-10(c) empty [] location.json -> tower-only."""
    _conn, _client, store, _requests = injected
    gate = SleepGate()

    for p in excerpt_dir.iterdir():
        if p.is_file():
            shutil.copy(p, tmp_path / p.name)
    with open(tmp_path / "location.json", "w", encoding="utf-8") as f:
        f.write("[]")
    with open(tmp_path / "location_all.json", "w", encoding="utf-8") as f:
        f.write("[]")

    app = PitwallApp(
        config=AppConfig(season=2026, replay_dir=str(tmp_path), replay_speed=60.0),
        store=store,
        replay_sleep=gate.sleep,
    )
    try:
        async with app.run_test(size=(80, 24)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.press("l")
            await pilot.pause()

            for _ in range(100):
                if len(gate.history) >= 1:
                    break
                await pilot.pause()
            else:
                raise AssertionError("Worker did not reach first sleep")  # noqa: TRY003 - the message names the sleep gate the worker missed

            status_widget = app.screen.query_one("#live-status", Static)
            table_widget = app.screen.query_one("#live-table", DataTable)
            map_widget = app.screen.query_one("#live-map", Static)

            assert table_widget.display is False
            assert map_widget.display is False

            gate.release()

            for _ in range(100):
                if len(gate.history) >= 2:
                    break
                await pilot.pause()

            assert str(status_widget.content) == "Replay ×60 · 20:30:00 UTC"
            assert table_widget.display is True
            assert map_widget.display is False
            assert table_widget.region.width == 80

            for _ in range(5):
                gate.release()

            await app.workers.wait_for_complete()
            await app.screen.workers.wait_for_complete()
            await pilot.pause()

            assert str(status_widget.content) == "Replay finished · 20:32:30 UTC"
            assert map_widget.display is False

            errors = [n.message for n in notifications(app) if n.severity == "error"]
            assert len(errors) == 0
    finally:
        for _ in range(10):
            gate.release()


@pytest.mark.asyncio
async def test_tower_colours_stepped(injected, excerpt_dir):
    """AC-8 coloured tower asserts for view all at tick 0 and end state."""
    _conn, _client, store, _requests = injected
    gate = SleepGate()
    app = PitwallApp(
        config=AppConfig(season=2026, replay_dir=str(excerpt_dir), replay_speed=60.0),
        store=store,
        replay_sleep=gate.sleep,
    )
    try:
        async with app.run_test(size=(80, 24)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            await pilot.press("l")
            await pilot.pause()

            # Poll until worker reaches first sleep
            for _ in range(100):
                if len(gate.history) >= 1:
                    break
                await pilot.pause()

            # Release tick 0
            gate.release()

            # Poll until worker reaches second sleep
            for _ in range(100):
                if len(gate.history) >= 2:
                    break
                await pilot.pause()

            table_widget = app.screen.query_one("#live-table", DataTable)

            # Check row 0 and 21 Drv styles at tick 0
            row0_drv = table_widget.get_row_at(0)[1]
            row21_drv = table_widget.get_row_at(21)[1]
            assert str(row0_drv.style) == "#00D7B6"
            assert str(row21_drv.style) == "#6C98FF"

            # Check all 22 styles at tick 0
            expected_styles_t0 = [
                "#00D7B6",
                "#00D7B6",
                "#4781D7",
                "#ED1131",
                "#ED1131",
                "#4781D7",
                "#00A1E8",
                "#6C98FF",
                "#00A1E8",
                "#9C9FA2",
                "#F47600",
                "#1868DB",
                "#229971",
                "#9C9FA2",
                "#F50537",
                "#F50537",
                "#909090",
                "#F47600",
                "#229971",
                "#909090",
                "#1868DB",
                "#6C98FF",
            ]
            actual_styles_t0 = [str(table_widget.get_row_at(i)[1].style) for i in range(22)]
            assert actual_styles_t0 == expected_styles_t0

            # Release the remaining 5 sleeps to finish the replay
            for _ in range(5):
                gate.release()

            await app.workers.wait_for_complete()
            await app.screen.workers.wait_for_complete()
            await pilot.pause()

            # Check all 22 styles at end state
            expected_styles_end = [
                "#00D7B6",
                "#00D7B6",
                "#4781D7",
                "#ED1131",
                "#ED1131",
                "#4781D7",
                "#00A1E8",
                "#6C98FF",
                "#00A1E8",
                "#9C9FA2",
                "#1868DB",
                "#229971",
                "#9C9FA2",
                "#F47600",
                "#F50537",
                "#F50537",
                "#F47600",
                "#909090",
                "#229971",
                "#909090",
                "#1868DB",
                "#6C98FF",
            ]
            actual_styles_end = [str(table_widget.get_row_at(i)[1].style) for i in range(22)]
            assert actual_styles_end == expected_styles_end
    finally:
        for _ in range(10):
            gate.release()
