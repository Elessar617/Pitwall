"""AC-4 on the screen: a data answer that is not readable JSON shows the usual message and keeps the app alive."""

import httpx
import pytest
from conftest import no_wait, notifications, wrap_transport
from live_screen_fakes import NOW, SleepGate, open_live
from textual.widgets import Static

from pitwall.app import PitwallApp
from pitwall.config import AppConfig

DEEP = b"[" * 200000
BAD_UTF8 = b"\xff\xfe["
NOT_JSON = b"not json"


async def _run_live(store, body: bytes) -> tuple[str, list[str], bool]:
    """Run the app with `--live`. The first request gets a 200 answer with `body`."""

    def handler(request):
        return httpx.Response(200, content=body)

    app = PitwallApp(
        config=AppConfig(season=2026, live=True),
        store=store,
        replay_sleep=SleepGate().sleep,
        now=lambda: NOW,
        openf1_transport=wrap_transport(handler),
        openf1_sleep=no_wait,
    )
    async with app.run_test(size=(120, 40)) as pilot:
        await open_live(app, pilot)
        await app.screen.workers.wait_for_complete()
        await pilot.pause()
        status = str(app.screen.query_one("#live-status", Static).content)
        return status, [n.message for n in notifications(app)], app.is_running


@pytest.mark.parametrize("body", [DEEP, BAD_UTF8], ids=["deep", "bad_utf8"])
async def test_an_unreadable_json_answer_shows_the_status_of_a_body_that_is_not_json(injected_store, body):
    _conn, _client, store, _requests = injected_store

    expected = await _run_live(store, NOT_JSON)
    got = await _run_live(store, body)

    assert got == expected
    assert got[0] == "Live unavailable — could not reach OpenF1."
    assert got[2] is True
