# ruff: noqa: RUF001 - the pinned screen literals contain ambiguous signs
"""Behavior tests for the live timing views: view cycling, isolation after a replay and the map panel border."""

import pytest
from live_timing_fakes import SleepGate
from textual.widgets import DataTable, Static

from pitwall.app import PitwallApp
from pitwall.config import AppConfig


def _check_the_view_binding():
    """Check the key binding that cycles the view."""
    # (h) Binding surface: LiveTimingScreen.BINDINGS check
    from pitwall.screens.live_timing import LiveTimingScreen

    binding_v = next((b for b in LiveTimingScreen.BINDINGS if b.key == "v"), None)
    assert binding_v is not None
    assert binding_v.action == "cycle_view"
    assert binding_v.description == "View"


async def _check_the_loading_replay_and_its_first_tick(pilot, app, gate):
    """Open the replay and check the loading state and the first tick."""
    await pilot.press("l")
    await pilot.pause()

    # Poll until worker reaches first sleep (loading state)
    for _ in range(100):
        if len(gate.history) >= 1:
            break
        await pilot.pause()
    else:
        raise AssertionError("Worker did not reach first sleep gate")  # noqa: TRY003 - the message names the sleep gate the worker missed

    status_widget = app.screen.query_one("#live-status", Static)
    table_widget = app.screen.query_one("#live-table", DataTable)
    map_widget = app.screen.query_one("#live-map", Static)

    assert str(status_widget.content) == "Loading replay…"
    assert table_widget.display is False

    # (f) Pressing v while table is hidden (loading state) -> no-op
    await pilot.press("v")
    await pilot.pause()
    assert str(status_widget.content) == "Loading replay…"

    # Release tick 0
    gate.release()

    # Poll until worker reaches second sleep
    for _ in range(100):
        if len(gate.history) >= 2:
            break
        await pilot.pause()
    else:
        raise AssertionError("Worker did not reach second sleep gate")  # noqa: TRY003 - the message names the sleep gate the worker missed

    assert str(status_widget.content) == "Replay ×60 · 20:30:00 UTC"
    assert table_widget.display is True
    assert map_widget.display is True
    initial_gate_count = len(gate.history)
    return status_widget, table_widget, map_widget, initial_gate_count


async def _check_the_lead_fight_view(pilot, gate, status_widget, table_widget, map_widget, initial_gate_count):
    """Cycle to the lead fight view and check the rows and the map markers."""
    # (a) press v -> lead fight
    await pilot.press("v")
    await pilot.pause()
    assert str(status_widget.content) == "Replay ×60 · 20:30:00 UTC · view: lead fight"
    assert table_widget.row_count == 5

    expected_acronyms_lead = ["RUS", "ANT", "VER", "HAM", "LEC"]
    expected_styles_lead = ["#00D7B6", "#00D7B6", "#4781D7", "#ED1131", "#ED1131"]
    actual_acronyms_lead = [str(table_widget.get_row_at(i)[1]) for i in range(5)]
    actual_styles_lead = [str(table_widget.get_row_at(i)[1].style) for i in range(5)]
    assert actual_acronyms_lead == expected_acronyms_lead
    assert actual_styles_lead == expected_styles_lead

    # Map shows only admitted drivers' markers
    # Locate all ● in the map_widget content and assert equality with the derived lead-view cells
    plain_map = map_widget.content.plain
    actual_marker_cells = set()
    for idx, char in enumerate(plain_map):
        if char == "●":
            row = idx // 57
            col = idx % 57
            actual_marker_cells.add((row, col))
    assert actual_marker_cells == {(2, 23), (3, 23), (8, 22), (9, 22), (13, 17)}

    # Sleep gate acquired zero additional times (still same history length)
    assert len(gate.history) == initial_gate_count


async def _check_the_other_views_in_order(pilot, status_widget, table_widget):
    """Cycle through the podium, points and all views, then back to lead fight."""
    # (b) v again -> podium fight
    await pilot.press("v")
    await pilot.pause()
    assert str(status_widget.content) == "Replay ×60 · 20:30:00 UTC · view: podium fight"
    assert table_widget.row_count == 4
    expected_acronyms_podium = ["RUS", "ANT", "VER", "HAM"]
    actual_acronyms_podium = [str(table_widget.get_row_at(i)[1]) for i in range(4)]
    assert actual_acronyms_podium == expected_acronyms_podium

    # (c) v again -> points fight
    await pilot.press("v")
    await pilot.pause()
    assert str(status_widget.content) == "Replay ×60 · 20:30:00 UTC · view: points fight"
    assert table_widget.row_count == 5
    expected_acronyms_points = ["LAW", "GAS", "BEA", "NOR", "SAI"]
    actual_acronyms_points = [str(table_widget.get_row_at(i)[1]) for i in range(5)]
    assert actual_acronyms_points == expected_acronyms_points
    # NOR style is present
    nor_drv = table_widget.get_row_at(3)[1]
    assert str(nor_drv.style) == "#F47600"

    # (d) v again -> wraps to all
    await pilot.press("v")
    await pilot.pause()
    assert str(status_widget.content) == "Replay ×60 · 20:30:00 UTC"
    assert table_widget.row_count == 22

    # Set view to lead fight before advancing
    await pilot.press("v")
    await pilot.pause()
    assert str(status_widget.content) == "Replay ×60 · 20:30:00 UTC · view: lead fight"


async def _check_the_finished_replay_views(pilot, app, gate, status_widget, table_widget):
    """Finish the replay with the lead view and check that the view still cycles."""
    # (e) Release remaining steps with lead view active
    for _ in range(5):
        gate.release()

    await app.workers.wait_for_complete()
    await app.screen.workers.wait_for_complete()
    await pilot.pause()

    assert str(status_widget.content) == "Replay finished · 20:32:30 UTC · view: lead fight"
    assert table_widget.row_count == 5
    expected_acronyms_end_lead = ["RUS", "ANT", "VER", "HAM", "LEC"]
    expected_styles_end_lead = ["#00D7B6", "#00D7B6", "#4781D7", "#ED1131", "#ED1131"]
    actual_acronyms_end_lead = [str(table_widget.get_row_at(i)[1]) for i in range(5)]
    actual_styles_end_lead = [str(table_widget.get_row_at(i)[1].style) for i in range(5)]
    assert actual_acronyms_end_lead == expected_acronyms_end_lead
    assert actual_styles_end_lead == expected_styles_end_lead

    # Pressing v after finish still cycles
    await pilot.press("v")
    await pilot.pause()
    assert str(status_widget.content) == "Replay finished · 20:32:30 UTC · view: podium fight"
    assert table_widget.row_count == 4


async def _check_the_view_after_navigation(pilot, app, requests, status_widget, table_widget):
    """Check that the view survives a trip to another screen, and the chassis isolation."""
    # (g) View persists across navigation
    # Set to lead fight
    await pilot.press("v")  # podium -> points
    await pilot.pause()
    await pilot.press("v")  # points -> all
    await pilot.pause()
    await pilot.press("v")  # all -> lead fight
    await pilot.pause()
    assert str(status_widget.content) == "Replay finished · 20:32:30 UTC · view: lead fight"

    # Press 's' (Schedule) then 'l' (Live)
    await pilot.press("s")
    await pilot.pause()
    assert app.screen.__class__.__name__ == "ScheduleScreen"

    await pilot.press("l")
    await pilot.pause()
    assert app.screen.__class__.__name__ == "LiveTimingScreen"
    assert str(status_widget.content) == "Loading replay…"
    assert table_widget.row_count == 0

    # (d) Chassis isolation checks
    assert app.sub_title == "season 2026 · data as of 14:30 UTC"
    assert len(requests) == 3


@pytest.mark.asyncio
async def test_view_cycling_ux(injected, excerpt_dir):
    """AC-9 View cycling UX (a)-(h) and chassis isolation."""
    _conn, _client, store, requests = injected
    gate = SleepGate()
    app = PitwallApp(
        config=AppConfig(season=2026, replay_dir=str(excerpt_dir), replay_speed=60.0),
        store=store,
        replay_sleep=gate.sleep,
    )
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()

            _check_the_view_binding()

            (
                status_widget,
                table_widget,
                map_widget,
                initial_gate_count,
            ) = await _check_the_loading_replay_and_its_first_tick(pilot, app, gate)

            await _check_the_lead_fight_view(pilot, gate, status_widget, table_widget, map_widget, initial_gate_count)

            await _check_the_other_views_in_order(pilot, status_widget, table_widget)

            await _check_the_finished_replay_views(pilot, app, gate, status_widget, table_widget)

            await _check_the_view_after_navigation(pilot, app, requests, status_widget, table_widget)
    finally:
        for _ in range(10):
            gate.release()


@pytest.mark.asyncio
async def test_post_replay_isolation(injected, excerpt_dir):
    """AC-11a post-replay chassis isolation (subtitle + exactly 3 requests after finished)."""
    _conn, _client, store, requests = injected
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

            await pilot.press("l")
            await pilot.pause()

            for _ in range(100):
                if len(gate.history) >= 1:
                    break
                await pilot.pause()

            for _ in range(6):
                gate.release()

            await app.workers.wait_for_complete()
            await app.screen.workers.wait_for_complete()
            await pilot.pause()

            status_widget = app.screen.query_one("#live-status", Static)
            assert str(status_widget.content) == "Replay finished · 20:32:30 UTC"

            assert app.sub_title == "season 2026 · data as of 14:30 UTC"
            assert len(requests) == 3
    finally:
        for _ in range(10):
            gate.release()


async def test_map_panel_border_and_title(injected, excerpt_dir):
    """AC-6: the map pane is a centered, round-bordered panel titled 'Track';
    the border/title are chrome — the braille content carries no border glyphs."""
    _conn, _client, store, _requests = injected
    gate = SleepGate()
    app = PitwallApp(
        config=AppConfig(season=2026, replay_dir=str(excerpt_dir), replay_speed=60.0),
        store=store,
        replay_sleep=gate.sleep,
    )
    async with app.run_test(size=(120, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        await pilot.press("l")
        await pilot.pause()
        for _ in range(100):
            if len(gate.history) >= 1:
                break
            await pilot.pause()
        else:
            raise AssertionError("worker did not reach first sleep gate")  # noqa: TRY003 - test gate-loop guard
        gate.release()
        for _ in range(100):
            if len(gate.history) >= 2:
                break
            await pilot.pause()
        else:
            raise AssertionError("worker did not reach second sleep gate")  # noqa: TRY003 - test gate-loop guard
        await pilot.pause()

        map_widget = app.screen.query_one("#live-map", Static)
        assert map_widget.display is True
        # Title is widget chrome (border_title), not part of the content.
        assert map_widget.border_title == "Track"
        # The round border is declared in CSS; the content string is the pure
        # braille grid with no border glyphs (R5).
        styles = map_widget.styles
        assert styles.border_top[0] == "round"
        assert styles.align_horizontal == "center"
        assert styles.align_vertical == "middle"
        content = map_widget.content
        plain = str(content.plain) if hasattr(content, "plain") else str(content)
        assert "╭" not in plain and "│" not in plain and "╰" not in plain
        assert "Track" not in plain
