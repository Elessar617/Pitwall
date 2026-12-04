"""The Live screen on the free feed. It replaces the live worker and the map pane of LiveTimingScreen and nothing else."""

import contextlib
from typing import Any

from textual import work
from textual.widgets import DataTable, Static

from pitwall.feedsource import FeedOptions, FeedSource, notices
from pitwall.openf1.replay import ReplayTick
from pitwall.screens.cells import plain_text
from pitwall.screens.live_timing import LiveTimingScreen, fold_events
from pitwall.screens.live_views import driver_styles

MAP_TITLE = "Track"


class FeedLiveScreen(LiveTimingScreen):
    """Timing tower on the free feed.

    The screen reads the names _state, _drivers, _stints, _styles, _has_map, _status_base, _refresh_display,
    _apply_map_layout and _init_table of LiveTimingScreen. A change of those names in the base class breaks it.
    """

    # The free feed has no circuit name, so the map caption shows the time only.
    _circuit_label: str | None = None

    def __init__(self, options: FeedOptions | None = None, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._options = options or FeedOptions()

    @work(exclusive=True, group="live-replay")
    async def _live_worker(self) -> None:
        status = self.query_one("#live-status", Static)
        table = self.query_one("#live-table", DataTable)
        map_widget = self.query_one("#live-map", Static)
        status.update(plain_text(notices.CONNECTING))
        await self._follow(table, map_widget)

    async def _follow(self, table: DataTable, map_widget: Static) -> None:
        """Follow the feed until it ends or until the worker is cancelled."""
        source = FeedSource(self._options, now=self.app.clock)
        self._init_table(table)
        self._has_map = False
        self._drivers, self._stints, self._styles = [], [], {}
        self._state = fold_events([])
        # Bound: the loop ends with the stream of the source, which stops after its own bounds, or at a cancel.
        async with contextlib.aclosing(source.ticks()) as ticks:
            async for tick in ticks:
                self._take_tick(tick, source, table, map_widget)

    def _take_tick(self, tick: ReplayTick, source: FeedSource, table: DataTable, map_widget: Static) -> None:
        self._state = fold_events(tick.events, self._state)
        self._drivers = list(source.drivers)
        self._stints = list(source.stints)
        self._styles = driver_styles(self._drivers)
        if not table.display and self._drivers:
            table.display = True
        self._show_map_notice(table, map_widget)
        text = self._data_status(source)
        if text is not None:
            self._status_base = text
        self._refresh_display()

    def _data_status(self, source: FeedSource) -> str | None:
        """Return the data status line, or None while the source has given no data."""
        age = source.age_s(self.app.clock())
        if source.data_head is None or age is None:
            return None
        return notices.data_status(source.data_head, age)

    def _show_map_notice(self, table: DataTable, map_widget: Static) -> None:
        """Show the fixed map notice in the map pane, or hide the pane when the terminal is narrow."""
        if not table.display:
            return
        self._apply_map_layout(table, map_widget)
        if map_widget.display:
            map_widget.update(plain_text(notices.MAP_NOTICE))
        map_widget.border_title = MAP_TITLE if map_widget.display else ""
