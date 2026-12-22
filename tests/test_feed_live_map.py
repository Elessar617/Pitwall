"""The estimated map on the feed Live screen (SPEC 24, criteria 25 to 29 and 41)."""

import asyncio
import re
from collections.abc import Callable
from typing import Any

import pytest
import rich.text
from f1feed_fakes import Conn, Drop, WaitFor, change_record, sse
from feed_live_fakes import (
    circuit_key_edit,
    edited_snapshot_script,
    head_script,
    heartbeat_after,
    make_screen_rig,
    parts_of,
    short_layout_edit,
    show_tower,
    timing_only_script,
    timing_records,
)
from live_screen_fakes import caption_row, wait_until
from rich.cells import cell_len
from textual.widgets import Static
from trackmodel_fakes import golden

from pitwall.feedsource import notices
from pitwall.trackmodel import TrackProblem

GLYPH = "●"
BRAILLE_BASE = "⠀"
LAST_TIMING_TIME = "13:45:38"
# The heartbeat of the snapshot, so the data time before the first change.
SNAPSHOT_TIME = "13:45:03"


def _plain(widget) -> str:
    content = widget.content
    return getattr(content, "plain", str(content))


def _glyphs(widget) -> int:
    return _plain(widget).count(GLYPH)


def _braille(widget) -> int:
    return sum(1 for char in _plain(widget) if char > BRAILLE_BASE)


async def _wait_for_status(rig, pilot, text: str) -> None:
    status, _, _ = parts_of(rig)
    await wait_until(pilot, lambda: text in str(status.content), f"status with {text}")


async def test_the_fixture_replay_shows_the_outline_and_19_markers():
    cells = golden()["fixture"]["cells"]
    rig = make_screen_rig(Conn(script=timing_only_script(WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        table = await show_tower(rig, pilot, 22)
        await _wait_for_status(rig, pilot, f"data to {LAST_TIMING_TIME}")
        _, _, map_widget = parts_of(rig)

        lines = _plain(map_widget).split("\n")
        assert map_widget.display is True
        assert map_widget.border_title == notices.MAP_TITLE_ESTIMATED
        assert (len(lines), {len(line) for line in lines}) == (32, {56})
        assert _glyphs(map_widget) == cells["marker_cells"] == 19
        assert _braille(map_widget) == cells["outline_cells_with_markers"] == 151
        assert table.row_count == 22


async def test_the_snapshot_alone_shows_the_outline_and_no_marker():
    cells = golden()["fixture"]["cells"]
    rig = make_screen_rig(Conn(script=head_script(WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        _, _, map_widget = parts_of(rig)

        assert map_widget.border_title == notices.MAP_TITLE_ESTIMATED
        assert _glyphs(map_widget) == 0
        assert _braille(map_widget) == cells["outline_cells"] == 170


async def test_a_car_with_no_estimate_has_no_marker_on_the_map():
    rig = make_screen_rig(Conn(script=timing_only_script(heartbeat_after(121), WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        await _wait_for_status(rig, pilot, "data to 13:47:39")
        _, _, map_widget = parts_of(rig)

        assert _glyphs(map_widget) == 0
        assert _braille(map_widget) == 170


async def test_the_view_key_keeps_the_estimated_title():
    rig = make_screen_rig(Conn(script=timing_only_script(WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        await _wait_for_status(rig, pilot, f"data to {LAST_TIMING_TIME}")
        _, _, map_widget = parts_of(rig)

        await pilot.press("v")
        await pilot.pause()

        assert map_widget.border_title == notices.MAP_TITLE_ESTIMATED


async def test_the_map_pane_is_hidden_at_width_80():
    rig = make_screen_rig(Conn(script=timing_only_script(WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(80, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        await _wait_for_status(rig, pilot, f"data to {LAST_TIMING_TIME}")
        _, _, map_widget = parts_of(rig)

        assert map_widget.display is False
        assert map_widget.border_title == ""


def _subtitle_of(widget: Static) -> str:
    return rich.text.Text.from_markup(widget.border_subtitle or "").plain


async def test_the_map_caption_names_the_circuit_and_the_data_time():
    rig = make_screen_rig(Conn(script=timing_only_script(WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        await _wait_for_status(rig, pilot, f"data to {LAST_TIMING_TIME}")
        status, _, map_widget = parts_of(rig)
        clock = re.search(r"\b\d{2}:\d{2}:\d{2}\b", str(status.content))

        assert clock is not None
        assert map_widget.display is True
        assert clock.group(0) == LAST_TIMING_TIME
        assert _subtitle_of(map_widget) == f"Yas Marina Circuit · {LAST_TIMING_TIME} UTC"
        assert _subtitle_of(map_widget) in caption_row(rig.app, map_widget)


def _circuit_edit(**fields: Any) -> Callable[[dict[str, Any]], None]:
    """Return an edit of a snapshot result that leaves the circuit with the key 70 and the given fields alone."""

    def edit(result: dict[str, Any]) -> None:
        result["SessionInfo"]["Meeting"]["Circuit"] = {"Key": 70, **fields}

    return edit


NO_NAME = {
    "missing": {},
    "null": {"ShortName": None},
    "a number": {"ShortName": 7},
    "white space": {"ShortName": " \n "},
}


@pytest.mark.parametrize("fields", NO_NAME.values(), ids=NO_NAME.keys())
async def test_the_map_caption_is_the_data_time_only_without_a_circuit_name(fields):
    rig = make_screen_rig(Conn(script=edited_snapshot_script(_circuit_edit(**fields), WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        _, _, map_widget = parts_of(rig)

        assert map_widget.border_title == notices.MAP_TITLE_ESTIMATED
        assert _subtitle_of(map_widget) == f"{SNAPSHOT_TIME} UTC"


async def test_the_map_caption_drops_the_old_circuit_at_a_session_switch():
    gate = asyncio.Event()
    switch = change_record("SessionInfo", {"Key": 11999}, timing_records()[-1]["arguments"][2])
    rig = make_screen_rig(Conn(script=timing_only_script(WaitFor(gate), sse(switch), WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        _, _, map_widget = parts_of(rig)
        await wait_until(pilot, lambda: _glyphs(map_widget) == 19, "the map of the old session")
        assert _subtitle_of(map_widget).startswith("Yas Marina Circuit · ")

        gate.set()
        await wait_until(pilot, lambda: _glyphs(map_widget) == 0, "the map of the new session")

        # The circuit key is the same, so the outline stays. The new session gave no name, so the caption has none.
        assert _braille(map_widget) == 170
        assert _subtitle_of(map_widget) == f"{LAST_TIMING_TIME} UTC"


@pytest.mark.parametrize("name", ["Autodromo Internazionale Enzo e Dino Ferrari", "N" * 64])
async def test_a_long_circuit_name_leaves_the_data_time_in_the_caption(name):
    script = edited_snapshot_script(_circuit_edit(ShortName=name), WaitFor(asyncio.Event()))
    rig = make_screen_rig(Conn(script=script))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        _, _, map_widget = parts_of(rig)

        row = caption_row(rig.app, map_widget)

        # The caption fills the row between the corners, and Textual did not cut it: the time is complete.
        assert row.startswith(f"╰─ {name[:10]}")
        assert row.endswith(f"\u2026 · {SNAPSHOT_TIME} UTC ─╯")
        assert cell_len(row) == map_widget.region.width


@pytest.mark.parametrize("name", ["x" + "\U0001f3fd" * 63, "\u3164" * 64], ids=["skin tones", "Hangul fillers"])
async def test_a_circuit_name_with_uncertain_cells_does_not_move_the_data_time(name):
    script = edited_snapshot_script(_circuit_edit(ShortName=name), WaitFor(asyncio.Event()))
    rig = make_screen_rig(Conn(script=script))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        _, _, map_widget = parts_of(rig)

        row = caption_row(rig.app, map_widget)

        # One character for each cell: a terminal with other cell counts than Textual shows the time at the same place.
        assert len(row) == map_widget.region.width
        assert row.endswith(f" {SNAPSHOT_TIME} UTC ─╯")


async def test_the_map_caption_shows_a_hostile_circuit_name_as_plain_text():
    script = edited_snapshot_script(_circuit_edit(ShortName="[b]Yas[/]\n\x1b[31m$x"), WaitFor(asyncio.Event()))
    rig = make_screen_rig(Conn(script=script))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        _, _, map_widget = parts_of(rig)

        assert f" [b]Yas[/] [31m$x · {SNAPSHOT_TIME} UTC " in caption_row(rig.app, map_widget)


async def test_the_map_caption_is_empty_while_the_pane_is_hidden():
    rig = make_screen_rig(Conn(script=timing_only_script(WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(80, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        await _wait_for_status(rig, pilot, f"data to {LAST_TIMING_TIME}")
        _, _, map_widget = parts_of(rig)

        assert map_widget.display is False
        assert map_widget.border_subtitle == ""


async def test_the_map_returns_when_the_terminal_gets_wide():
    gate = asyncio.Event()
    rig = make_screen_rig(Conn(script=timing_only_script(WaitFor(gate), heartbeat_after(0), WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(80, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        await _wait_for_status(rig, pilot, f"data to {LAST_TIMING_TIME}")
        _, _, map_widget = parts_of(rig)
        assert map_widget.display is False

        await pilot.resize_terminal(120, 40)
        await pilot.pause()
        gate.set()
        await wait_until(pilot, lambda: map_widget.display, "the pane shows")

        assert map_widget.border_title == notices.MAP_TITLE_ESTIMATED
        assert _glyphs(map_widget) == 19


async def _wait_for_pane_text(pilot, widget, text: str) -> None:
    await wait_until(pilot, lambda: _plain(widget) == text, f"the pane text {text[:20]}")


def _bad_file(_key: int) -> TrackProblem:
    return TrackProblem("bad_file")


MAP_PROBLEMS = {
    "unknown-circuit": (circuit_key_edit(71), None, notices.MAP_NO_CIRCUIT),
    "other-layout": (short_layout_edit, None, notices.MAP_LAYOUT),
    "bad-data-file": (circuit_key_edit(70), _bad_file, notices.MAP_BAD_DATA),
}


@pytest.mark.parametrize(("edit", "tracks", "text"), MAP_PROBLEMS.values(), ids=MAP_PROBLEMS.keys())
async def test_each_map_problem_shows_its_text_and_the_tower_still_works(edit, tracks, text):
    rig = make_screen_rig(Conn(script=edited_snapshot_script(edit, WaitFor(asyncio.Event()))), tracks=tracks)
    async with rig.app.run_test(size=(120, 40)) as pilot:
        table = await show_tower(rig, pilot, 22)
        _, _, map_widget = parts_of(rig)

        assert map_widget.display is True
        assert map_widget.border_title == "Track"
        assert isinstance(map_widget.content, rich.text.Text)
        assert map_widget.content.plain == text
        assert map_widget.content.spans == []
        assert table.row_count == 22


async def test_a_reconnect_clears_the_markers_and_the_outline_follows_the_new_state():
    gate, next_gate = asyncio.Event(), asyncio.Event()
    first = Conn(script=timing_only_script(Drop()))
    second = Conn(conn_id="id-2", script=[*head_script()[:2], WaitFor(gate), *timing_only_script()[2:], Drop()])
    third = Conn(
        conn_id="id-3", script=edited_snapshot_script(short_layout_edit, WaitFor(next_gate), WaitFor(asyncio.Event()))
    )
    rig = make_screen_rig(first, second, third)
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        _, _, map_widget = parts_of(rig)
        await wait_until(pilot, lambda: _glyphs(map_widget) == 19, "19 markers")

        (await rig.sleep.arrived(2.0)).release()
        await wait_until(pilot, lambda: _glyphs(map_widget) == 0 and _braille(map_widget) == 170, "the snapshot map")
        gate.set()
        await wait_until(pilot, lambda: _glyphs(map_widget) == 19, "the markers return")

        # The second drop in a row doubles the reconnect wait of the client.
        (await rig.sleep.arrived(4.0)).release()
        await _wait_for_pane_text(pilot, map_widget, notices.MAP_LAYOUT)
        assert _braille(map_widget) == 0
        assert map_widget.border_title == "Track"


async def test_the_pane_follows_a_circuit_switch_without_a_new_snapshot():
    gate = asyncio.Event()
    changes = timing_records()
    switch = change_record("SessionInfo", {"Meeting": {"Circuit": {"Key": 71}}}, changes[99]["arguments"][2])
    script = [
        *head_script(),
        *(sse(r) for r in changes[:100]),
        WaitFor(gate),
        sse(switch),
        *(sse(r) for r in changes[100:]),
        WaitFor(asyncio.Event()),
    ]
    rig = make_screen_rig(Conn(script=script))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        _, _, map_widget = parts_of(rig)
        await wait_until(pilot, lambda: _glyphs(map_widget) >= 1, "a marker before the switch")
        assert map_widget.border_title == notices.MAP_TITLE_ESTIMATED
        assert _braille(map_widget) > 0

        gate.set()
        await _wait_for_pane_text(pilot, map_widget, notices.MAP_NO_CIRCUIT)

        assert map_widget.border_title == "Track"
        assert _braille(map_widget) == 0


async def test_the_map_text_clears_the_subtitle():
    gate = asyncio.Event()
    changes = timing_records()
    switch = change_record("SessionInfo", {"Meeting": {"Circuit": {"Key": 71}}}, changes[99]["arguments"][2])
    script = [
        *head_script(),
        *(sse(r) for r in changes[:100]),
        WaitFor(gate),
        sse(switch),
        *(sse(r) for r in changes[100:]),
        WaitFor(asyncio.Event()),
    ]
    rig = make_screen_rig(Conn(script=script))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        _, _, map_widget = parts_of(rig)
        await wait_until(pilot, lambda: _glyphs(map_widget) >= 1, "a marker before the switch")
        assert _subtitle_of(map_widget).endswith("UTC")

        gate.set()
        await _wait_for_pane_text(pilot, map_widget, notices.MAP_NO_CIRCUIT)

        assert map_widget.border_subtitle == ""
