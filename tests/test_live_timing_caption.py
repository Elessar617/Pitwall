from live_screen_fakes import SleepGate, wait_until
from textual.widgets import Static

from pitwall.app import PitwallApp
from pitwall.config import AppConfig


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
