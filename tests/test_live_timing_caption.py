"""The map caption of a replay names the circuit only when the recording gives the name."""

import re

import pytest
from live_screen_fakes import SleepGate, caption_row, wait_until
from textual.widgets import Static

from pitwall.app import PitwallApp
from pitwall.config import AppConfig


async def caption_of(store, replay_dir) -> tuple[str, str]:
    """Play the first tick of a recording. Return the caption and the bottom border of the map pane on the terminal."""
    gate = SleepGate()
    app = PitwallApp(
        config=AppConfig(season=2026, replay_dir=str(replay_dir), replay_speed=60.0),
        store=store,
        replay_sleep=gate.sleep,
    )
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            await pilot.press("l")
            await wait_until(pilot, lambda: len(gate.history) >= 1, "first replay sleep")
            gate.release()
            await wait_until(pilot, lambda: len(gate.history) >= 2, "second replay sleep")
            await pilot.pause()

            map_widget = app.screen.query_one("#live-map", Static)
            assert map_widget.display is True
            return str(map_widget.border_subtitle), caption_row(app, map_widget)
    finally:
        gate.release(10)


async def test_replay_map_caption_keeps_montreal(injected_store, excerpt_dir):
    _conn, _client, store, _requests = injected_store

    caption, row = await caption_of(store, excerpt_dir)

    assert caption == "Montreal · 20:30:00 UTC"
    assert f" {caption} " in row


async def test_a_recording_of_another_circuit_shows_its_own_name(injected_store, recording_with):
    _conn, _client, store, _requests = injected_store

    caption, row = await caption_of(store, recording_with(circuit_short_name="Spa-Francorchamps"))

    assert caption == "Spa-Francorchamps · 20:30:00 UTC"
    assert f" {caption} " in row


@pytest.mark.parametrize("name", [..., None, " \n ", 7], ids=["missing", "null", "white space", "a number"])
async def test_a_recording_with_no_circuit_name_shows_the_time_only(injected_store, recording_with, name):
    _conn, _client, store, _requests = injected_store

    caption, _row = await caption_of(store, recording_with(circuit_short_name=name))

    assert caption == "20:30:00 UTC"


async def test_a_recording_with_no_manifest_shows_the_time_only(injected_store, recording_with):
    _conn, _client, store, _requests = injected_store
    recording = recording_with()
    (recording / "manifest.json").unlink()

    caption, _row = await caption_of(store, recording)

    # With no manifest, the replay starts at its first event, so the time is another one.
    assert re.fullmatch(r"\d{2}:\d{2}:\d{2} UTC", caption)


async def test_a_long_circuit_name_of_a_recording_leaves_the_time_in_the_caption(injected_store, recording_with):
    _conn, _client, store, _requests = injected_store

    _caption, row = await caption_of(store, recording_with(circuit_short_name="N" * 64))

    assert row.startswith("╰─ NNNN")
    assert row.endswith("\u2026 · 20:30:00 UTC ─╯")


async def test_a_name_of_a_recording_with_uncertain_cells_does_not_move_the_time(injected_store, recording_with):
    _conn, _client, store, _requests = injected_store

    _caption, row = await caption_of(store, recording_with(circuit_short_name="x" + "\U0001f3fd" * 63))

    # One character for each cell: a terminal with other cell counts than Textual shows the time at the same place.
    assert len(row) == 58
    assert row.endswith("─ x · 20:30:00 UTC ─╯")


async def test_the_caption_shows_a_hostile_name_of_a_recording_as_plain_text(injected_store, recording_with):
    _conn, _client, store, _requests = injected_store

    _caption, row = await caption_of(store, recording_with(circuit_short_name="[b]Spa[/]\n\x1b[31m$x"))

    assert " [b]Spa[/] [31m$x · 20:30:00 UTC " in row
