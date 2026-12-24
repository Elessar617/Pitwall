"""Notices, the age of the data and leave-and-return on the feed screen (SPEC 23, criteria 27 to 29)."""

import asyncio

import httpx
import pytest
from conftest import notifications
from f1feed_fakes import Conn, Drop, Raise, WaitFor, change_record, snapshot_record, sse
from feed_live_fakes import (
    NOW0,
    feed_screen,
    head_script,
    make_screen_rig,
    open_feed_live,
    parts_of,
    race_state,
    show_tower,
    wait_tower,
)
from live_screen_fakes import wait_until

from pitwall.f1feed import FeedRefusedError
from pitwall.feedsource import notices

# The status line ends with the session name that the feed reports (SPEC 25, criterion 24).
# The Practice 2 snapshot holds a heartbeat time. The hand-made race state holds none, so its data head is the wall time.
FRESH_P2 = "Live · data to 13:45:03 UTC · last change 0 s ago · Practice 2"
FRESH_RACE = "Live · data to 13:50:00 UTC · last change 0 s ago · Race"


def bad_change():
    """A change record with a time stamp that the client cannot read, so the source restarts."""
    return sse(change_record("WeatherData", {"AirTemp": "20"}, "not a time"))


def race_snapshot_script():
    return [sse({}), sse(snapshot_record(dict(race_state().topics))), WaitFor(asyncio.Event())]


def lost_connection(snapshot):
    """A connection that gives a snapshot, and then the network goes away with no error, so the read timeout ends it."""
    return Conn(script=[*snapshot, Raise(httpx.ReadTimeout("no data"))])


def no_network():
    raise httpx.ConnectError("down")


def toasts_of(app):
    return [(n.message, n.severity, n.markup) for n in notifications(app)]


async def test_restart_shows_a_warning_toast_once_and_resets_the_state():
    first = Conn(script=head_script(bad_change()))
    second = Conn(conn_id="id-2", script=race_snapshot_script())
    rig = make_screen_rig(first, second)
    async with rig.app.run_test(size=(120, 40)) as pilot:
        table = await show_tower(rig, pilot, 22)
        assert len(feed_screen(rig)._state[0]) == 22

        (await rig.sleep.arrived(2.0)).release()
        await wait_until(pilot, lambda: table.row_count == 3, "tower of the new snapshot")

        assert set(feed_screen(rig)._state[0]) == {1, 3, 63}
        assert toasts_of(rig.app) == [(notices.RESTARTING.format(n=1, m=3), "warning", False)]
        assert str(parts_of(rig)[0].content) == FRESH_RACE


async def test_two_restarts_with_no_tick_give_two_toasts():
    first = Conn(script=head_script(bad_change()))
    second = Conn(conn_id="id-2", script=[sse({}), b"data: not json\x1e\n"])
    third = Conn(conn_id="id-3", script=race_snapshot_script())
    rig = make_screen_rig(first, second, third)
    async with rig.app.run_test(size=(120, 40)) as pilot:
        table = await show_tower(rig, pilot, 22)

        (await rig.sleep.arrived(2.0)).release()
        (await rig.sleep.arrived(4.0)).release()
        await wait_until(pilot, lambda: table.row_count == 3, "tower of the third snapshot")

        assert [text for text, _, _ in toasts_of(rig.app)] == [
            notices.RESTARTING.format(n=1, m=3),
            notices.RESTARTING.format(n=2, m=3),
        ]


@pytest.mark.parametrize("stamp", ["9999-12-31T23:59:59-05:00", "0001-01-01T00:00:00+05:00"])
async def test_an_out_of_range_change_stamp_restarts_and_keeps_the_screen(stamp):
    first = Conn(script=head_script(sse(change_record("WeatherData", {"AirTemp": "20"}, stamp))))
    second = Conn(conn_id="id-2", script=race_snapshot_script())
    rig = make_screen_rig(first, second)
    async with rig.app.run_test(size=(120, 40)) as pilot:
        table = await show_tower(rig, pilot, 22)

        (await rig.sleep.arrived(2.0)).release()
        await wait_until(pilot, lambda: table.row_count == 3, "tower of the new snapshot")

        assert all(worker.error is None for worker in feed_screen(rig).workers)
        assert toasts_of(rig.app) == [(notices.RESTARTING.format(n=1, m=3), "warning", False)]
        assert str(parts_of(rig)[0].content) == FRESH_RACE


async def test_a_client_reconnect_after_a_restart_shows_no_second_toast():
    first = Conn(script=head_script(bad_change()))
    second = Conn(conn_id="id-2", script=head_script(Drop()))
    third = Conn(conn_id="id-3", script=race_snapshot_script())
    rig = make_screen_rig(first, second, third)
    async with rig.app.run_test(size=(120, 40)) as pilot:
        table = await show_tower(rig, pilot, 22)

        (await rig.sleep.arrived(2.0)).release()
        await wait_until(pilot, lambda: rig.fake.negotiates == 2, "second negotiate")
        (await rig.sleep.arrived(2.0)).release()
        await wait_until(pilot, lambda: table.row_count == 3, "tower of the third snapshot")

        assert rig.fake.negotiates == 3
        assert feed_screen(rig)._source is not None
        assert set(feed_screen(rig)._state[0]) == {1, 3, 63}
        assert toasts_of(rig.app) == [(notices.RESTARTING.format(n=1, m=3), "warning", False)]


async def test_a_short_loss_connects_again_with_no_key_and_no_toast():
    """Step 1 of the failure drill in ship/live-validation-checklist.md."""
    rig = make_screen_rig(lost_connection(head_script()), Conn(conn_id="id-2", script=race_snapshot_script()))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        table = await show_tower(rig, pilot, 22)

        (await rig.sleep.arrived(2.0)).release()
        await wait_until(pilot, lambda: table.row_count == 3, "tower of the new connection")

        assert str(parts_of(rig)[0].content) == FRESH_RACE
        assert toasts_of(rig.app) == []


async def test_a_long_loss_stops_and_only_the_keys_start_the_feed_again():
    """Steps 2 to 4 of the failure drill in ship/live-validation-checklist.md."""
    down = [Conn(on_negotiate=no_network) for _ in range(4)]
    rig = make_screen_rig(lost_connection(head_script()), *down, Conn(conn_id="id-6", script=race_snapshot_script()))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        table = await show_tower(rig, pilot, 22)
        for delay in (2.0, 4.0, 8.0, 16.0):
            (await rig.sleep.arrived(delay)).release()
        await wait_until(pilot, lambda: bool(notifications(rig.app)), "stop toast")
        await rig.app.screen.workers.wait_for_complete()
        await pilot.pause()

        status, _, map_widget = parts_of(rig)
        assert str(status.content) == notices.STOP_DROPPED
        assert toasts_of(rig.app) == [(notices.STOP_DROPPED, "error", False)]
        assert (table.display, table.row_count, map_widget.display) == (True, 22, True)
        # No attempt waits, so a network that comes back changes nothing.
        assert (rig.fake.negotiates, rig.sleep.pending) == (5, 0)

        await pilot.press("s")
        await pilot.press("l")
        await wait_tower(rig, pilot, 3)

        assert str(parts_of(rig)[0].content) == FRESH_RACE


async def test_fatal_error_shows_the_stop_text_in_status_and_toast():
    rig = make_screen_rig(Conn(negotiate_status=403))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await open_feed_live(rig, pilot)
        await wait_until(pilot, lambda: bool(notifications(rig.app)), "stop toast")
        await rig.app.screen.workers.wait_for_complete()
        await pilot.pause()

        text = notices.STOP_REFUSED.format(exc=FeedRefusedError(403))
        assert "F1 may have restricted the free feed" in text
        assert str(parts_of(rig)[0].content) == text
        assert toasts_of(rig.app) == [(text, "error", False)]


async def test_a_stop_text_has_no_name_of_the_tower_view():
    """Item "Status texts" of ship/live-validation-checklist.md: only the data status ends with the name of the view."""
    rig = make_screen_rig(lost_connection(head_script()), Conn(negotiate_status=403))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        status, _, _ = parts_of(rig)
        await pilot.press("v")
        await pilot.pause()
        assert str(status.content).endswith(" · view: lead fight")

        (await rig.sleep.arrived(2.0)).release()
        await wait_until(pilot, lambda: bool(notifications(rig.app)), "stop toast")
        await rig.app.screen.workers.wait_for_complete()
        await pilot.pause()

        assert str(status.content) == notices.STOP_REFUSED.format(exc=FeedRefusedError(403))


async def test_status_shows_the_age_of_the_last_change():
    rig = make_screen_rig(Conn(script=head_script(WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)

        assert str(parts_of(rig)[0].content) == FRESH_P2
        assert rig.now() == NOW0


async def test_refresh_age_updates_the_status_and_adds_stale():
    rig = make_screen_rig(Conn(script=head_script(WaitFor(asyncio.Event()))))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        table = await show_tower(rig, pilot, 22)
        rows_before = [table.get_row_at(row) for row in range(3)]

        rig.now.advance(125)
        feed_screen(rig)._refresh_age()
        await pilot.pause()

        assert (
            str(parts_of(rig)[0].content)
            == "Live · data to 13:45:03 UTC · last change 2 min 05 s ago · Practice 2 · stale"
        )
        assert [table.get_row_at(row) for row in range(3)] == rows_before


async def test_refresh_age_does_nothing_before_the_first_data():
    rig = make_screen_rig(Conn(holds={"negotiate"}))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await open_feed_live(rig, pilot)
        await rig.fake.wait_reached("negotiate")
        waiting = str(parts_of(rig)[0].content)

        feed_screen(rig)._refresh_age()
        await pilot.pause()

        assert waiting == notices.WAITING.format(session_name="Practice 2")
        assert str(parts_of(rig)[0].content) == waiting


async def test_leaving_the_screen_closes_the_feed_client_and_returning_restarts():
    first = Conn(script=head_script(WaitFor(asyncio.Event())))
    second = Conn(conn_id="id-2", script=head_script(WaitFor(asyncio.Event())))
    rig = make_screen_rig(first, second)
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        screen = feed_screen(rig)

        await pilot.press("s")
        await wait_until(pilot, lambda: rig.transport.closed == 1, "client closed after leaving")
        assert all(stream.closed for stream in rig.fake.streams)
        screen._refresh_age()

        await pilot.press("l")
        await wait_until(pilot, lambda: rig.fake.negotiates == 2, "second negotiate")
        await wait_tower(rig, pilot, 22)

        assert rig.fake.negotiates == 2
        assert str(parts_of(rig)[0].content) == FRESH_P2


async def test_toasts_are_sent_with_markup_off():
    rig = make_screen_rig(Conn(negotiate_status=403))
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await open_feed_live(rig, pilot)
        await wait_until(pilot, lambda: bool(notifications(rig.app)), "stop toast")

        toasts = notifications(rig.app)
        assert [(t.severity, t.markup) for t in toasts] == [("error", False)]
        assert "\x1b" not in toasts[0].message
