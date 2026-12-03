"""The replay worker shows the same frames at speed 10 as it did before it was split into helpers.

The JSON file holds one frame for each wait of the replay engine and the final frame. A frame holds the
status text, the two display flags, the map subtitle, and the sha256 of the table rows and of the map text.
"""

import asyncio
import hashlib
import json
from pathlib import Path

import httpx
from textual.widgets import DataTable, Static

from pitwall.app import PitwallApp
from pitwall.config import AppConfig

TRANSCRIPT = Path(__file__).parent / "fixtures" / "replay" / "live_replay_transcript.json"
REPLAY_SPEED = 10.0
SCREEN_SIZE = (120, 40)
# Bound of the wait for the last frame. One pause lets the event loop run once.
MAX_PAUSES = 5000


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode("utf-8")).hexdigest()


def _snapshot(screen) -> dict:
    status = screen.query_one("#live-status", Static)
    table = screen.query_one("#live-table", DataTable)
    map_widget = screen.query_one("#live-map", Static)
    rows = [[str(cell) for cell in table.get_row_at(index)] for index in range(table.row_count)]
    return {
        "status": str(status.content),
        "table_display": table.display,
        "map_display": map_widget.display,
        "map_subtitle": str(map_widget.border_subtitle),
        "table_sha256": _digest(rows),
        "map_sha256": _digest(str(map_widget.content)),
    }


async def _play(recording: Path, db_path: str) -> dict:
    frames: list[dict] = []
    holder: dict = {}

    async def sleep(seconds: float) -> None:
        frames.append(_snapshot(holder["app"].screen))
        await asyncio.sleep(0)

    transport = httpx.MockTransport(lambda request: httpx.Response(503))
    config = AppConfig(season=2026, replay_dir=str(recording), replay_speed=REPLAY_SPEED, db_path=db_path)
    app = PitwallApp(config, transport=transport, replay_sleep=sleep)
    holder["app"] = app
    async with app.run_test(size=SCREEN_SIZE) as pilot:
        await pilot.press("l")
        for _ in range(MAX_PAUSES):
            await pilot.pause()
            if str(app.screen.query_one("#live-status", Static).content).startswith("Replay finished"):
                break
        else:
            raise AssertionError("the replay never finished")  # noqa: TRY003 - the message names the failure for the reader
        await pilot.pause()
        return {"frames": frames, "final": _snapshot(app.screen)}


async def test_replay_worker_shows_the_same_frames(excerpt_dir, tmp_path):
    expected = json.loads(TRANSCRIPT.read_text(encoding="utf-8"))

    shown = await _play(excerpt_dir, str(tmp_path / "cache.db"))

    assert shown["frames"] == expected["frames"]
    assert shown["final"] == expected["final"]
