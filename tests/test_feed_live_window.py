"""The feed screen connects only inside a session window (SPEC 23, criterion 26)."""

from datetime import UTC, datetime, timedelta

from conftest import notifications
from f1feed_fakes import Conn
from feed_live_fakes import NOW0, FakeStore, make_race, make_screen_rig, open_feed_live, parts_of
from live_screen_fakes import wait_until

from pitwall.feedsource import notices

QUALIFYING = datetime(2026, 12, 5, 14, 0, tzinfo=UTC)


async def settled(rig, pilot):
    """Show the screen and wait until its status line leaves the connecting text."""
    await open_feed_live(rig, pilot)
    status, table, map_widget = parts_of(rig)
    await wait_until(pilot, lambda: str(status.content) != notices.CONNECTING, "status after connecting")
    return status, table, map_widget


async def test_outside_a_window_the_screen_shows_the_next_session_and_makes_no_request():
    races = [make_race(start=NOW0 + timedelta(days=2), sessions={"qualifying": QUALIFYING})]
    rig = make_screen_rig(Conn(), races=races)
    async with rig.app.run_test(size=(120, 40)) as pilot:
        status, table, map_widget = await settled(rig, pilot)

        expected = notices.UPCOMING.format(
            label="Qualifying", race_name="Abu Dhabi Grand Prix", start="2026-12-05 14:00"
        )
        assert str(status.content) == expected
        assert table.display is False
        assert map_widget.display is False
        assert rig.fake.requests == []
        assert notifications(rig.app) == []


async def test_no_session_text_when_the_season_is_over():
    races = [make_race(start=NOW0 - timedelta(days=30), sessions={"qualifying": NOW0 - timedelta(days=31)})]
    rig = make_screen_rig(Conn(), races=races)
    async with rig.app.run_test(size=(120, 40)) as pilot:
        status, table, _ = await settled(rig, pilot)

        assert str(status.content) == notices.NO_SESSION
        assert table.display is False
        assert rig.fake.requests == []


async def test_schedule_failure_shows_the_schedule_text():
    store = FakeStore([], fail_schedule_from_call=2)
    rig = make_screen_rig(Conn(), store=store)
    async with rig.app.run_test(size=(120, 40)) as pilot:
        status, table, map_widget = await settled(rig, pilot)
        await wait_until(pilot, lambda: bool(notifications(rig.app)), "schedule toast")

        assert str(status.content) == notices.NO_SCHEDULE
        assert (table.display, map_widget.display) == (False, False)
        toasts = notifications(rig.app)
        assert [(t.severity, t.markup) for t in toasts] == [("error", False)]
        assert toasts[0].message.endswith("[bold]down[/bold][2J")
        assert rig.fake.requests == []


async def test_a_missing_store_shows_the_schedule_text_and_no_toast():
    rig = make_screen_rig(Conn())
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await rig.app.workers.wait_for_complete()
        rig.app.store = None
        await pilot.press("l")
        status, table, _ = parts_of(rig)
        await wait_until(pilot, lambda: str(status.content) == notices.NO_SCHEDULE, "schedule text")

        assert table.display is False
        assert notifications(rig.app) == []
        assert rig.fake.requests == []
