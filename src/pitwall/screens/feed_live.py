"""The Live screen on the free feed. It replaces the live worker and the map pane of LiveTimingScreen and nothing else."""

import contextlib
import sqlite3
from datetime import UTC
from typing import Any

from rich.text import Text
from textual import work
from textual.css.query import NoMatches
from textual.widgets import DataTable, Static

from pitwall.errors import JolpicaError
from pitwall.feedsource import FeedOptions, FeedSource, SessionChoice, choose_session, notices
from pitwall.openf1.replay import ReplayTick
from pitwall.screens.cells import plain_text
from pitwall.screens.live_timing import LiveTimingScreen, fold_events
from pitwall.screens.live_views import VIEWS, driver_styles
from pitwall.screens.track_map import build_outline, build_projection
from pitwall.trackmodel import TrackModel, draw_points

# The status line shows the age of the last change. A timer moves it once for each second.
AGE_REFRESH_S = 1.0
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
        # The source of the running worker. None before it starts and after it ends.
        self._source: FeedSource | None = None
        # The track and the text that the pane shows now. A tick that finds other values draws the pane again.
        self._drawn_track: TrackModel | None = None
        self._drawn_text: str | None = None
        # The count of restart texts of the source that the screen has shown as toasts.
        self._shown = 0

    def on_mount(self) -> None:
        # Textual runs this handler and then LiveTimingScreen.on_mount, which starts the worker. So no super() call.
        self.set_interval(AGE_REFRESH_S, self._refresh_age)

    def _show_text(self, text: str, status: Static, table: DataTable, map_widget: Static) -> None:
        """Show a text in the status line and hide the table and the map."""
        status.update(plain_text(text))
        table.display = False
        map_widget.display = False

    def _upcoming_text(self, choice: SessionChoice) -> str:
        if choice.state != "upcoming" or choice.start is None:
            return notices.NO_SESSION
        start = f"{choice.start.astimezone(UTC):%Y-%m-%d %H:%M}"
        return notices.UPCOMING.format(label=choice.label, race_name=choice.race_name, start=start)

    async def _choose_session(self, status: Static, table: DataTable, map_widget: Static) -> SessionChoice | None:
        """Return the session to follow, or None after the screen showed why it cannot follow one."""
        store = self.app.store
        if store is None:
            self._show_text(notices.NO_SCHEDULE, status, table, map_widget)
            return None
        try:
            result = await store.get_schedule(self.app.config.season)
        except (JolpicaError, sqlite3.Error) as exc:
            self._show_text(notices.NO_SCHEDULE, status, table, map_widget)
            self.app.show_error(str(exc))
            return None
        return choose_session(result.data, self.app.clock())

    @work(exclusive=True, group="live-replay")
    async def _live_worker(self) -> None:
        status = self.query_one("#live-status", Static)
        table = self.query_one("#live-table", DataTable)
        map_widget = self.query_one("#live-map", Static)
        status.update(plain_text(notices.CONNECTING))
        choice = await self._choose_session(status, table, map_widget)
        if choice is None:
            return
        if choice.state != "open":
            self._show_text(self._upcoming_text(choice), status, table, map_widget)
            return
        await self._follow(choice, status, table, map_widget)

    async def _follow(self, choice: SessionChoice, status: Static, table: DataTable, map_widget: Static) -> None:
        """Follow the feed until it ends, and show the stop text when the source stopped."""
        source = FeedSource(self._options, now=self.app.clock)
        self._init_table(table)
        self._has_map = False
        self._markers = {}
        self._drawn_track, self._drawn_text = None, None
        self._drivers, self._stints, self._styles = [], [], {}
        self._state = fold_events([])
        status.update(plain_text(notices.WAITING.format(session_name=choice.label)))
        generation = 0
        self._shown = 0
        self._source = source
        # Bound: the loop ends with the stream of the source, which stops after its own bounds, or at a cancel.
        try:
            async with contextlib.aclosing(source.ticks()) as ticks:
                async for tick in ticks:
                    if source.generation != generation:
                        generation = source.generation
                        self._restart_view()
                    self._notify_restarts(source)
                    self._take_tick(tick, source, table, map_widget)
                    if self._is_closing():
                        break
        finally:
            self._source = None
        if source.stop is not None:
            self._show_stop(source.stop)

    def _restart_view(self) -> None:
        """Drop the folded state of the old connection."""
        self._state = fold_events([])

    def _notify_restarts(self, source: FeedSource) -> None:
        """Show one toast for each restart text that the screen has not shown. Two restarts with no tick give two toasts."""
        for text in source.restart_notices[self._shown :]:
            self.app.notify(text, severity="warning", markup=False)
        self._shown = len(source.restart_notices)

    def _take_tick(self, tick: ReplayTick, source: FeedSource, table: DataTable, map_widget: Static) -> None:
        self._state = fold_events(tick.events, self._state)
        self._drivers = list(source.drivers)
        self._stints = list(source.stints)
        self._styles = driver_styles(self._drivers)
        if not table.display and self._drivers:
            table.display = True
        self._show_map(source, table, map_widget)
        text = self._data_status(source)
        if text is not None:
            self._status_base = text
        self._refresh_display()

    def _data_status(self, source: FeedSource) -> str | None:
        """Return the data status line with the session name of the feed, or None while the source has given no data."""
        age = source.age_s(self.app.clock())
        if source.data_head is None or age is None:
            return None
        view = VIEWS[self.view_index]
        return notices.data_status(
            source.data_head, age, source.session_name, None if view.key == "all" else view.label
        )

    def _get_status_text(self, base_status: str) -> Text:
        """Return the status as plain text. The data status of the feed holds its own view text, so none follows it."""
        return plain_text(base_status)

    def action_cycle_view(self) -> None:
        """Change the view, then rebuild the status line, which holds the view text."""
        super().action_cycle_view()
        self._refresh_age()

    def _show_map(self, source: FeedSource, table: DataTable, map_widget: Static) -> None:
        """Follow the map state of the source on each tick, and hide the pane when the terminal is narrow.

        Invariant: the pane draws the map only while the source has a track and no text. In every other state it shows
        the text of the source and no outline, so an old outline never stays after the circuit or the layout changes.
        """
        if not table.display:
            return
        self._apply_map_layout(table, map_widget)
        track, text = source.map_track, source.map_text
        if track is not self._drawn_track or text != self._drawn_text:
            self._drawn_track, self._drawn_text = track, text
            self._has_map = track is not None and text is None
            if self._has_map and track is not None:
                points = draw_points(track)
                self._projection = build_projection(points)
                self._outline = build_outline(points, self._projection)
        self._markers = source.markers() if self._has_map else {}
        if not self._has_map:
            map_widget.update(plain_text(text or ""))
            map_widget.border_title = MAP_TITLE if map_widget.display else ""
            map_widget.border_subtitle = ""

    def _refresh_display(self) -> None:
        """Draw the base view, then keep the estimated title. The base method sets the plain title on each call."""
        super()._refresh_display()
        try:
            map_widget = self.query_one("#live-map", Static)
        except NoMatches:
            return
        if self._has_map and map_widget.display:
            map_widget.border_title = notices.MAP_TITLE_ESTIMATED

    def _show_stop(self, text: str) -> None:
        """Show the stop text in the status line and in one error toast."""
        self._status_base = text
        self._refresh_display()
        self.app.show_error(text)

    def _refresh_age(self) -> None:
        """Re-read the clock and update the status line only. A timer calls it once for each second."""
        source = self._source
        text = None if source is None else self._data_status(source)
        if text is None:
            return
        try:
            status = self.query_one("#live-status", Static)
        except NoMatches:
            return
        self._status_base = text
        status.update(self._get_status_text(text))
