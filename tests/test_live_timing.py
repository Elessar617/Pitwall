# ruff: noqa: RUF001 - the pinned screen literals contain ambiguous signs
"""Behavior tests for the live timing screen: format helpers, replay states and chassis isolation."""

import shutil
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from conftest import notifications
from live_timing_fakes import SleepGate
from textual.widgets import DataTable, Static

from pitwall.app import PitwallApp
from pitwall.config import AppConfig
from pitwall.screens.live_timing import (
    build_tower_rows,
    fold_events,
    format_interval,
    format_lap_time,
    format_speed,
)


def test_format_helpers():
    """AC-8 format helper literals."""
    assert format_interval(None) == "—"
    assert format_interval(0.0) == "—"
    assert format_interval(0.506) == "+0.506"
    assert format_interval("+1 LAP") == "+1 LAP"

    assert format_lap_time(None) == "—"
    assert format_lap_time(76.545) == "1:16.545"
    assert format_lap_time(66.068) == "1:06.068"
    assert format_lap_time(45.5) == "45.500"

    assert format_speed(60.0) == "×60"
    assert format_speed(1.5) == "×1.5"


def test_end_state_rows_full_table(excerpt_dir):
    """AC-7 full-table equality via the pure fold/row helpers."""
    from pitwall.openf1.replay import load_session, merge_events

    session = load_session(excerpt_dir)
    events = merge_events(session)

    # Fold all events
    state = fold_events(events)
    rows = build_tower_rows(state, session.drivers, session.stints)

    expected_rows = [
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
    assert rows == expected_rows


def _check_equal_positions_order(drivers):
    """Check that drivers with equal positions sort by driver number."""
    from pitwall.openf1.replay import ReplayEvent

    # 4. two drivers with equal position order by driver_number.
    ev_equal = [
        ReplayEvent(
            ts=datetime(2026, 6, 10, tzinfo=UTC), kind="position", payload=SimpleNamespace(driver_number=1, position=2)
        ),
        ReplayEvent(
            ts=datetime(2026, 6, 10, tzinfo=UTC), kind="position", payload=SimpleNamespace(driver_number=2, position=2)
        ),
        ReplayEvent(
            ts=datetime(2026, 6, 10, tzinfo=UTC), kind="position", payload=SimpleNamespace(driver_number=3, position=1)
        ),
    ]
    state4 = fold_events(ev_equal)
    rows4 = build_tower_rows(state4, drivers, [])
    assert rows4[0][1] == "RIC"
    assert rows4[1][1] == "NOR"
    assert rows4[2][1] == "SAR"


def test_pure_helpers_edges():
    """Unit edges on synthetic events."""
    # A driver with no position sorts after all positioned drivers by driver_number;
    # two drivers with equal position order by driver_number;
    # events for a driver number absent from drivers produce no row;
    # the fold returns new state objects (input state unmutated).
    from pitwall.openf1.models import SessionDriver
    from pitwall.openf1.replay import ReplayEvent

    # The list is in descending driver order. A stable sort keeps the input order of equal keys,
    # so a sort without the driver number fails checks 3 and 4.
    drivers = [
        SessionDriver(driver_number=3, name_acronym="RIC", full_name="Daniel Ricciardo", team_name="RB"),
        SessionDriver(driver_number=2, name_acronym="SAR", full_name="Logan Sargeant", team_name="Williams"),
        SessionDriver(driver_number=1, name_acronym="NOR", full_name="Lando Norris", team_name="McLaren"),
    ]

    # 1. the fold returns new state objects (input state unmutated).
    state0 = fold_events([])
    ev1 = ReplayEvent(
        ts=datetime(2026, 6, 10, tzinfo=UTC), kind="position", payload=SimpleNamespace(driver_number=1, position=2)
    )
    state1 = fold_events([ev1], state0)
    assert state0[0] == {}
    assert state1[0] == {1: 2}

    # 2. events for a driver number absent from drivers produce no row.
    ev2 = ReplayEvent(
        ts=datetime(2026, 6, 10, tzinfo=UTC), kind="position", payload=SimpleNamespace(driver_number=99, position=1)
    )
    state2 = fold_events([ev2], state1)
    rows2 = build_tower_rows(state2, drivers, [])
    assert len(rows2) == 3
    acronyms = [r[1] for r in rows2]
    assert "NOR" in acronyms
    assert "SAR" in acronyms
    assert "RIC" in acronyms

    # 3. A driver with no position sorts after all positioned drivers by driver_number.
    state3 = fold_events([], state1)
    rows3 = build_tower_rows(state3, drivers, [])
    assert rows3[0][1] == "NOR"
    assert rows3[1][1] == "SAR"
    assert rows3[2][1] == "RIC"

    _check_equal_positions_order(drivers)


async def _check_the_tick_0_table(pilot, gate, status_widget, table_widget):
    """Release tick 0 and check the table columns and its first and last rows."""
    # 2. Release tick 0 (catch-up tick)
    gate.release()

    # Poll until worker reaches second sleep (gate.history has 2 items)
    for _ in range(100):
        if len(gate.history) >= 2:
            break
        await pilot.pause()
    else:
        raise AssertionError("Worker did not reach second sleep gate")  # noqa: TRY003 - the message names the sleep gate the worker missed

    assert str(status_widget.content) == "Replay ×60 · 20:30:00 UTC"
    assert table_widget.display is True
    assert table_widget.row_count == 22

    # Check column labels (AC-9)
    labels = [str(col.label) for col in table_widget.columns.values()]
    assert labels == ["Pos", "Drv", "Int", "Gap", "Last", "Tyre"]

    # Check row 0 and row 21
    row0 = [str(c) for c in table_widget.get_row_at(0)]
    row21 = [str(c) for c in table_widget.get_row_at(21)]
    assert row0 == ["1", "RUS", "—", "—", "—", "S"]
    assert row21 == ["22", "LIN", "—", "—", "—", "M"]


_FINAL_ROWS = [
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


@pytest.mark.asyncio
async def test_replay_states_stepped(injected, excerpt_dir):
    """AC-9 gate-stepped screen states."""
    _conn, _client, store, _requests = injected
    gate = SleepGate()
    app = PitwallApp(
        config=AppConfig(season=2026, replay_dir=str(excerpt_dir), replay_speed=60.0),
        store=store,
        replay_sleep=gate.sleep,
    )

    try:
        async with app.run_test(size=(80, 24)) as pilot:
            # Await initial season load
            await app.workers.wait_for_complete()
            await pilot.pause()

            # Press 'l' to mount LiveTimingScreen
            await pilot.press("l")
            await pilot.pause()

            # Poll until worker reaches the first sleep (gate.history has 1 item)
            for _ in range(100):
                if len(gate.history) >= 1:
                    break
                await pilot.pause()
            else:
                raise AssertionError("Worker did not reach first sleep gate")  # noqa: TRY003 - the message names the sleep gate the worker missed

            # 1. Loading state (gate closed)
            status_widget: Any = app.screen.query_one("#live-status", Static)
            assert str(status_widget.content) == "Loading replay…"
            table_widget = app.screen.query_one("#live-table", DataTable)
            assert table_widget.display is False

            await _check_the_tick_0_table(pilot, gate, status_widget, table_widget)

            # 3. Release the remaining 5 sleeps to finish the replay
            for _ in range(5):
                gate.release()

            # Wait for the exclusive worker to finish
            await app.workers.wait_for_complete()
            await app.screen.workers.wait_for_complete()
            await pilot.pause()

            # Status is finished
            assert str(status_widget.content) == "Replay finished · 20:32:30 UTC"

            # Assert full-table equality with AC-7 expected rows
            expected_rows = _FINAL_ROWS
            actual_rows = [[str(c) for c in table_widget.get_row_at(i)] for i in range(22)]
            assert actual_rows == [list(r) for r in expected_rows]
    finally:
        for _ in range(10):
            gate.release()


@pytest.mark.asyncio
async def test_no_session_state(injected):
    """AC-10(a) replay_dir=None."""
    _conn, _client, store, _requests = injected
    sleep_calls: list[float] = []

    async def recording_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)

    app = PitwallApp(
        config=AppConfig(season=2026, replay_dir=None),
        store=store,
        replay_sleep=recording_sleep,
    )
    async with app.run_test() as pilot:
        await app.workers.wait_for_complete()
        await pilot.press("l")
        await pilot.pause()

        status_widget = app.screen.query_one("#live-status", Static)
        assert str(status_widget.content) == "No live session — start pitwall with --live or --replay <fixtures-dir>."
        table_widget = app.screen.query_one("#live-table", DataTable)
        assert table_widget.display is False
        map_widget = app.screen.query_one("#live-map", Static)
        assert map_widget.display is False

        # AC-9f: press v in no-replay state -> no-op: status text unchanged, view stays all
        assert getattr(app.screen, "view_index") == 0  # noqa: B009 - the screen type has no view_index attribute
        await pilot.press("v")
        await pilot.pause()
        assert str(status_widget.content) == "No live session — start pitwall with --live or --replay <fixtures-dir>."
        assert getattr(app.screen, "view_index") == 0  # noqa: B009 - the screen type has no view_index attribute

        # No live-replay worker ran: no worker carries the group, and the
        # injected sleep recorder never fired (public-API proof, no patching).
        await app.workers.wait_for_complete()
        assert not [w for w in app.workers if w.group == "live-replay"]
        assert sleep_calls == []


@pytest.mark.asyncio
async def test_load_error_state(injected, tmp_path):
    """AC-10(b) invalid drivers.json."""
    _conn, _client, store, _requests = injected

    with open(tmp_path / "drivers.json", "w", encoding="utf-8") as f:
        f.write("invalid json")
    for filename in ["laps.json", "intervals.json", "position.json", "stints.json", "pit.json", "race_control.json"]:
        with open(tmp_path / filename, "w", encoding="utf-8") as f:
            f.write("[]")

    app = PitwallApp(
        config=AppConfig(season=2026, replay_dir=str(tmp_path)),
        store=store,
    )
    async with app.run_test() as pilot:
        await app.workers.wait_for_complete()
        await pilot.press("l")
        await app.screen.workers.wait_for_complete()
        await pilot.pause()

        status_widget: Any = app.screen.query_one("#live-status", Static)
        assert str(status_widget.content) == "Replay unavailable — failed to load replay data."
        table_widget = app.screen.query_one("#live-table", DataTable)
        assert table_widget.display is False
        map_widget = app.screen.query_one("#live-map", Static)
        assert map_widget.display is False

        # Exactly one error notification
        errors = [n.message for n in notifications(app) if n.severity == "error"]
        assert len(errors) == 1


@pytest.mark.asyncio
async def test_no_events_state(injected, excerpt_dir, tmp_path):
    """AC-10(c) empty stream arrays."""
    _conn, _client, store, _requests = injected
    shutil.copy(excerpt_dir / "drivers.json", tmp_path / "drivers.json")
    shutil.copy(excerpt_dir / "stints.json", tmp_path / "stints.json")
    for filename in ["laps.json", "intervals.json", "position.json", "pit.json", "race_control.json"]:
        with open(tmp_path / filename, "w", encoding="utf-8") as f:
            f.write("[]")

    app = PitwallApp(
        config=AppConfig(season=2026, replay_dir=str(tmp_path)),
        store=store,
    )
    async with app.run_test() as pilot:
        await app.workers.wait_for_complete()
        await pilot.press("l")
        await app.screen.workers.wait_for_complete()
        await pilot.pause()

        status_widget: Any = app.screen.query_one("#live-status", Static)
        assert str(status_widget.content) == "Replay unavailable — replay data contains no events."
        table_widget = app.screen.query_one("#live-table", DataTable)
        assert table_widget.display is False
        map_widget = app.screen.query_one("#live-map", Static)
        assert map_widget.display is False


async def _activate_the_live_screen(pilot, app, requests):
    """Check the season load, then open the live screen with the l key."""
    # Season load requests == 3
    assert len(requests) == 3

    # Footer Live label
    assert any(b.key == "l" and b.description == "Live" for b in app.BINDINGS)

    # Activates LiveTimingScreen
    await pilot.press("l")
    await pilot.pause()
    live_screen = app.screen
    assert live_screen.__class__.__name__ == "LiveTimingScreen"

    # Re-press no-op
    await pilot.press("l")
    await pilot.pause()
    assert app.screen is live_screen
    return live_screen


async def _wait_for_tick_0(pilot, gate, live_screen):
    """Wait for the first and second sleep and check the status text."""
    status_widget: Any = live_screen.query_one("#live-status", Static)
    assert str(status_widget.content) == "Loading replay…"

    # Wait until worker reaches first sleep
    for _ in range(100):
        if len(gate.history) >= 1:
            break
        await pilot.pause()
    else:
        raise AssertionError("Worker did not reach first sleep gate")  # noqa: TRY003 - the message names the sleep gate the worker missed

    # Release tick 0
    gate.release()

    # Wait until worker reaches second sleep
    for _ in range(100):
        if len(gate.history) >= 2:
            break
        await pilot.pause()
    else:
        raise AssertionError("Worker did not reach second sleep gate")  # noqa: TRY003 - the message names the sleep gate the worker missed

    assert str(status_widget.content) == "Replay ×60 · 20:30:00 UTC"
    return status_widget


async def _check_that_wandering_keeps_the_state(pilot, app, requests, live_screen, status_widget):
    """Leave and come back to the live screen and check the chassis."""
    # Wander s -> l preserves state
    await pilot.press("s")
    await pilot.pause()
    assert app.screen.__class__.__name__ == "ScheduleScreen"

    await pilot.press("l")
    await pilot.pause()
    assert app.screen is live_screen
    assert str(status_widget.content) == "Loading replay…"

    # Subtitle still season 2026 · data as of 14:30 UTC
    assert app.sub_title == "season 2026 · data as of 14:30 UTC"

    # Jolpica requests still 3
    assert len(requests) == 3


async def _check_the_screen_rotation_and_quit(pilot, app):
    """Cycle through the other screens, return to live and press q mid-replay."""
    # Rotation intact (n, r, p, s)
    for key, name in [
        ("n", "StandingsScreen"),
        ("r", "ResultsScreen"),
        ("p", "ProfilesScreen"),
        ("s", "ScheduleScreen"),
    ]:
        await pilot.press(key)
        await pilot.pause()
        assert app.screen.__class__.__name__ == name

    # Switch back to live
    await pilot.press("l")
    await pilot.pause()

    # Press q mid-replay (with sleep gate closed/waiting)
    await pilot.press("q")


@pytest.mark.asyncio
async def test_chassis_isolation_and_quit(injected, excerpt_dir):
    """AC-12 nav, subtitle, Jolpica recorder requests, q mid-replay clean exit."""
    _conn, client, store, requests = injected
    gate = SleepGate()
    app = PitwallApp(
        config=AppConfig(season=2026, replay_dir=str(excerpt_dir), replay_speed=60.0),
        store=store,
        replay_sleep=gate.sleep,
    )

    try:
        async with app.run_test() as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()

            live_screen = await _activate_the_live_screen(pilot, app, requests)

            status_widget = await _wait_for_tick_0(pilot, gate, live_screen)

            await _check_that_wandering_keeps_the_state(pilot, app, requests, live_screen, status_widget)

            await _check_the_screen_rotation_and_quit(pilot, app)
    finally:
        for _ in range(10):
            gate.release()

    # Outside block is clean exit
    await client.aclose()
