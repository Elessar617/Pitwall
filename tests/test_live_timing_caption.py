import pytest
from live_screen_fakes import SESSION_ROW, OpenF1Server, SleepGate, build_app, open_live, wait_until
from rich.text import Text
from textual.widgets import Static

from pitwall.app import PitwallApp
from pitwall.config import AppConfig


async def caption_for(store, excerpt_dir, extra_row: dict) -> str:
    server = OpenF1Server(excerpt_dir, session_row={**SESSION_ROW, **extra_row})
    gate = SleepGate()
    app = build_app(store, server, gate)
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await open_live(app, pilot)
            await wait_until(pilot, lambda: len(gate.history) >= 1, "first poll sleep")
            gate.release()
            await wait_until(pilot, lambda: len(gate.history) >= 2, "second poll sleep")
            map_widget = app.screen.query_one("#live-map", Static)
            assert map_widget.display is True
            assert map_widget.border_title == "Track"
            return Text.from_markup(map_widget.border_subtitle or "").plain
    finally:
        gate.release(10)


@pytest.mark.parametrize(
    ("extra_row", "expected"),
    [
        ({"circuit_short_name": "Silverstone"}, "Silverstone · 20:32:29 UTC"),
        ({"location": "Spa"}, "Spa · 20:32:29 UTC"),
        ({"circuit_short_name": "Silverstone", "location": "Spa"}, "Silverstone · 20:32:29 UTC"),
        ({}, "20:32:29 UTC"),
        ({"circuit_short_name": "[red]x[/red]"}, "[red]x[/red] · 20:32:29 UTC"),
    ],
    ids=["circuit", "location-only", "circuit-wins", "no-label", "markup-stays-plain"],
)
async def test_live_map_caption_names_the_circuit_of_the_session(injected_store, excerpt_dir, extra_row, expected):
    _conn, _client, store, _requests = injected_store

    caption = await caption_for(store, excerpt_dir, extra_row)

    assert caption == expected
    assert "Montreal" not in caption


async def test_replay_map_caption_keeps_montreal(injected_store, excerpt_dir):
    _conn, _client, store, _requests = injected_store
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
            await pilot.press("l")
            await wait_until(pilot, lambda: len(gate.history) >= 1, "first replay sleep")
            gate.release()
            await wait_until(pilot, lambda: len(gate.history) >= 2, "second replay sleep")

            map_widget = app.screen.query_one("#live-map", Static)
            assert map_widget.border_subtitle == "Montreal · 20:30:00 UTC"
    finally:
        gate.release(10)


async def test_live_caption_is_gone_while_the_map_is_hidden(injected_store, excerpt_dir):
    _conn, _client, store, _requests = injected_store
    server = OpenF1Server(excerpt_dir)
    gate = SleepGate()
    app = build_app(store, server, gate)
    try:
        async with app.run_test(size=(80, 24)) as pilot:
            await open_live(app, pilot)
            await wait_until(pilot, lambda: len(gate.history) >= 1, "first poll sleep")
            gate.release()
            await wait_until(pilot, lambda: len(gate.history) >= 2, "second poll sleep")

            map_widget = app.screen.query_one("#live-map", Static)
            assert map_widget.display is False
            assert map_widget.border_subtitle == ""
    finally:
        gate.release(10)
