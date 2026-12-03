"""AC-36 on the screen: an unexpected error of a request shows the usual message and does not crash the app."""

from conftest import no_wait, notifications, wrap_transport
from live_screen_fakes import NOW, SleepGate, open_live
from textual.widgets import Static

from pitwall.app import PitwallApp
from pitwall.config import AppConfig

SECRET = "pw-SECRET-1"  # noqa: S105 - made-up test value


async def test_a_runtime_error_in_the_transport_shows_could_not_reach_and_keeps_the_app_alive(injected_store):
    _conn, _client, store, _requests = injected_store
    seen = []

    def handler(request):
        seen.append(request)
        raise RuntimeError(SECRET)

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
        texts = [n.message for n in notifications(app)]

        assert status == "Live unavailable — could not reach OpenF1."
        assert len(seen) == 1
        assert app.is_running
        assert all(SECRET not in text for text in texts)
        assert texts
