"""The status line of the feed screen takes one row at width 80 in each state, and the view key rebuilds it."""

import asyncio
from datetime import UTC, datetime

import pytest
from f1feed_fakes import Conn, WaitFor
from feed_live_fakes import edited_snapshot_script, feed_screen, make_screen_rig, parts_of, show_tower

from pitwall.feedsource import notices

HEARTBEAT = datetime(2026, 12, 4, 13, 45, 3, tzinfo=UTC)
# The labels of the four views of the tower, in the order of the key `v`. The first view shows no text.
VIEW_LABELS = [None, "lead fight", "podium fight", "points fight"]
AGES = [0, 119, 3_599, 360_000]


def _rig_with_name(name):
    def edit(result):
        result["SessionInfo"]["Name"] = name

    return make_screen_rig(Conn(script=edited_snapshot_script(edit, WaitFor(asyncio.Event()))))


@pytest.mark.parametrize("name", [None, "Gran Premio de M\u00e9xico", "N" * 64])
async def test_the_status_line_takes_one_row_at_width_80_in_each_state(name):
    rig = _rig_with_name(name)
    seen = {}
    async with rig.app.run_test(size=(80, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        status, _, _ = parts_of(rig)
        elapsed = 0
        for age in AGES:
            rig.now.advance(age - elapsed)
            elapsed = age
            feed_screen(rig)._refresh_age()
            await pilot.pause()
            for label in VIEW_LABELS:
                seen[(age, label)] = (status.region.height, str(status.content))
                await pilot.press("v")
                await pilot.pause()

    assert len(seen) == len(AGES) * len(VIEW_LABELS)
    assert {state: rows for state, (rows, _) in seen.items() if rows != 1} == {}
    assert {state: text for state, (_, text) in seen.items()} == {
        (age, label): notices.data_status(HEARTBEAT, age, name, label) for age, label in seen
    }


async def test_the_view_key_rebuilds_the_status_line():
    rig = _rig_with_name("Race")
    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        status, _, _ = parts_of(rig)
        assert str(status.content).endswith(" · Race")

        await pilot.press("v")
        await pilot.pause()
        assert str(status.content).endswith(" · Race · view: lead fight")

        for _ in range(3):
            await pilot.press("v")
            await pilot.pause()
        assert str(status.content).endswith(" · Race")
        assert "view:" not in str(status.content)
