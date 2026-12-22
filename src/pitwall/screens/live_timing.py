# ruff: noqa: RUF001, RUF002 - the multiplication sign is the speed label in the UI
import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

import rich.text
from textual import events, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.css.query import NoMatches
from textual.message import Message
from textual.widgets import DataTable, Static
from textual.worker import Worker

from pitwall.errors import DataParseError
from pitwall.openf1 import (
    TICK_INTERVAL_S,
    LocationFeed,
    ReplayDataError,
    ReplayEngine,
    ReplayEvent,
    ReplaySession,
    load_location_all,
    load_session,
    merge_events,
)
from pitwall.screens import live_status
from pitwall.screens.base import PitwallScreen
from pitwall.screens.cells import plain_text
from pitwall.screens.live_views import (
    VIEWS,
    build_view_rows,
    driver_styles,
    filter_markers,
)
from pitwall.screens.live_views import (
    build_tower_rows as build_tower_rows,
)
from pitwall.screens.live_views import (
    format_interval as format_interval,
)
from pitwall.screens.live_views import (
    format_lap_time as format_lap_time,
)
from pitwall.screens.live_views import (
    tyre_for as tyre_for,
)
from pitwall.screens.track_map import (
    LocationPoint,
    MapProjection,
    build_outline,
    build_projection,
    render_map,
)

# Invariant: the limit is the width of the tower plus the width of the map pane in DEFAULT_CSS (48 + 58 cells). A
# narrower row cuts the right end of the pane, so the tower stands alone there.
MAP_MIN_SPLIT_WIDTH = 106


def format_speed(speed: float) -> str:
    """Format replay speed.

    >>> format_speed(60.0)
    '×60'
    >>> format_speed(1.5)
    '×1.5'
    """
    return f"×{speed:g}"


def fold_events(
    events: Sequence[ReplayEvent],
    state: tuple[
        dict[int, int], dict[int, tuple[float | str | None, float | str | None]], dict[int, float], dict[int, int]
    ]
    | None = None,
) -> tuple[dict[int, int], dict[int, tuple[float | str | None, float | str | None]], dict[int, float], dict[int, int]]:
    """Fold events to get end-state mapping of drivers timing attributes.

    Returns new state objects (input state unmutated).
    """
    if state is None:
        positions: dict[int, int] = {}
        intervals: dict[int, tuple[float | str | None, float | str | None]] = {}
        last_laps: dict[int, float] = {}
        current_laps: dict[int, int] = {}
    else:
        positions = dict(state[0])
        intervals = dict(state[1])
        last_laps = dict(state[2])
        current_laps = dict(state[3])

    for e in events:
        drv_num = getattr(e.payload, "driver_number", None)
        if drv_num is None:
            continue

        if e.kind == "position":
            positions[drv_num] = e.payload.position
        elif e.kind == "interval":
            intervals[drv_num] = (e.payload.interval, e.payload.gap_to_leader)
        elif e.kind == "lap_started":
            current_laps[drv_num] = e.payload.lap_number
        elif e.kind == "lap_completed":
            last_laps[drv_num] = e.payload.lap_duration

    return positions, intervals, last_laps, current_laps


class LiveBody(Horizontal):
    """The row that holds the tower and the map pane. It tells the screen its width at each new size."""

    @dataclass
    class Resized(Message):
        """The row has a new size. The terminal has one, or the Keys panel of Textual takes columns from the row."""

        width: int

    def on_resize(self, event: events.Resize) -> None:
        self.post_message(self.Resized(event.size.width))


class LiveTimingScreen(PitwallScreen):
    """Timing tower screen driven by OpenF1 session replay."""

    BINDINGS: ClassVar[list[Binding]] = [
        Binding("v", "cycle_view", "View"),
    ]

    DEFAULT_CSS = """
    LiveTimingScreen #live-body {
        height: 1fr;
    }
    LiveTimingScreen #live-table {
        width: 48;
        height: 1fr;
    }
    LiveTimingScreen #live-table.tower-only {
        width: 80;
    }
    LiveTimingScreen #live-map {
        width: 58;
        height: 34;
        align: center middle;
        border: round;
        border-title-align: center;
    }
    """

    # Circuit name for the map caption, from the recording or from the live feed. None gives a caption with the time only.
    _circuit_label: str | None = None

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.view_index = 0
        # True from the start of a worker until the user leaves the screen.
        self._worker_started = False
        # The width of the row that holds the tower and the map pane. 0 until its first layout.
        self._body_width = 0
        # True from the first layout of the map pane until a new start. A resize changes nothing while it is False.
        self._has_pane = False

    def compose_body(self) -> ComposeResult:
        if self.app.config.live:
            msg = "Connecting to live session…"
        elif self.app.config.replay_dir:
            msg = "Loading replay…"
        else:
            msg = "No live session — start pitwall with --live or --replay <fixtures-dir>."
        yield Static(msg, id="live-status")
        with LiveBody(id="live-body"):
            table = DataTable(id="live-table")
            table.display = False
            table.add_class("tower-only")
            yield table

            map_widget = Static(id="live-map")
            map_widget.border_title = ""
            map_widget.border_subtitle = ""
            map_widget.display = False
            yield map_widget

    def on_mount(self) -> None:
        self._start_worker()

    def on_screen_resume(self) -> None:
        # Textual posts ScreenResume at the first show too. The flag keeps that to one start,
        # even when the first worker has already ended by itself.
        if self._worker_started or not (self.app.config.live or self.app.config.replay_dir):
            return
        self._reset_for_restart()
        self._start_worker()

    def _start_worker(self) -> None:
        self._worker_started = True
        if self.app.config.live:
            self._live_worker()
        elif self.app.config.replay_dir:
            self._replay_worker()

    def _reset_for_restart(self) -> None:
        """Return the screen to its loading state before a new worker starts after a return."""
        status = self.query_one("#live-status", Static)
        table = self.query_one("#live-table", DataTable)
        map_widget = self.query_one("#live-map", Static)
        status.update("Connecting to live session…" if self.app.config.live else "Loading replay…")
        table.display = False
        map_widget.display = False
        map_widget.border_title = ""
        map_widget.border_subtitle = ""
        self._has_pane = False

    def on_resize(self) -> None:
        """Hide the map pane before Textual draws a terminal that is too narrow for it. The row tells its width later."""
        self._follow_width(min(self._body_width, self.size.width))

    def on_live_body_resized(self, event: LiveBody.Resized) -> None:
        self._follow_width(event.width)

    def _follow_width(self, width: int) -> None:
        """Follow a new width at once, because the next tick can be late and a replay that ended gives none.

        This draws the map pane only, so the tower keeps its cursor and its scroll position.
        """
        self._body_width = width
        if not self._has_pane:
            return
        try:
            table = self.query_one("#live-table", DataTable)
            map_widget = self.query_one("#live-map", Static)
        except NoMatches:
            # A widget has left the DOM, because the screen is closing.
            return
        self._apply_map_layout(table, map_widget)
        self._draw_map(map_widget)

    def on_screen_suspend(self) -> None:
        # NASA style comment:
        # Concurrency: Cancels all background live polling and replay workers
        # when the user switches away from the LiveTimingScreen.
        self.workers.cancel_group(self, "live-replay")
        self._worker_started = False

    def on_unmount(self) -> None:
        # NASA style comment:
        # Concurrency: Cancels all background live polling and replay workers
        # when the LiveTimingScreen is unmounted/removed from the screen stack.
        self.workers.cancel_group(self, "live-replay")

    def _init_map(
        self, location_points: Sequence[LocationPoint]
    ) -> tuple[bool, MapProjection | None, tuple[str, ...] | None, LocationFeed | None]:
        """Initialize projection, outline, and feed if points exist."""
        # NASA style comment:
        # Invariant: Empty points list returns False indicator with None values to safely
        # bypass map rendering, preventing division-by-zero during bounding box calculation.
        if not location_points:
            return False, None, None, None

        projection = build_projection(location_points)
        outline = build_outline(location_points, projection)
        feed = LocationFeed(list(location_points))  # ty: ignore[invalid-argument-type] - Protocol/model unification below
        return True, projection, outline, feed

    def _init_table(self, table: DataTable) -> None:
        """Clear and initialize timing table columns."""
        table.clear(columns=True)
        table.add_columns("Pos", "Drv", "Int", "Gap", "Last", "Tyre")

    def _apply_map_layout(self, table: DataTable, map_widget: Static) -> None:
        """Show the map beside the tower only when the row is wide enough for both."""
        self._has_pane = True
        if self._body_width >= MAP_MIN_SPLIT_WIDTH:
            map_widget.display = True
            table.remove_class("tower-only")
        else:
            map_widget.display = False
            table.add_class("tower-only")

    def _show_unavailable(
        self,
        message: str,
        status: Static,
        table: DataTable,
        map_widget: Static,
        exc: Exception | None = None,
    ) -> None:
        """Show an unavailable status, hide data widgets, and optionally notify."""
        status.update(message)
        table.display = False
        map_widget.display = False
        if exc is not None:
            self.app.show_error(str(exc))

    def action_cycle_view(self) -> None:
        table = self.query_one("#live-table", DataTable)
        if not table.display:
            return
        self.view_index = (self.view_index + 1) % len(VIEWS)
        self._refresh_display()

    def _is_data_bearing(self, status_str: str) -> bool:
        return status_str.startswith(("Replay ", "Live · ", "Live ended "))

    def _get_status_text(self, base_status: str) -> rich.text.Text:
        # SEC-1: the live status embeds replay/API-sourced session_name; render
        # via Text so no field is interpreted as Rich markup.
        view = VIEWS[self.view_index]
        if not self._is_data_bearing(base_status) or view.key == "all":
            return plain_text(base_status)
        return plain_text(f"{base_status} · view: {view.label}")

    def _is_closing(self) -> bool:
        """Return True when Textual closes the screen, so a worker that reads this stops without a query.

        Textual 8.2.7 sets its pruning flag on the screen and on all its children before it removes any child (`App._prune`).
        Both the exit of the app and the removal of the screen call it. `display` is False from then on, and it stays
        True while another screen covers this one or while code removes a single pane on purpose.
        """
        return not self.display

    def _refresh_display(self) -> None:
        """Draw the screen. Draw nothing when a widget has left the DOM, because the screen is closing."""
        try:
            table = self.query_one("#live-table", DataTable)
            map_widget = self.query_one("#live-map", Static)
            status = self.query_one("#live-status", Static)
        except NoMatches:
            return
        self._draw_display(table, map_widget, status)

    def _draw_display(self, table: DataTable, map_widget: Static, status: Static) -> None:
        """Shared render logic for LiveTimingScreen using instance context."""
        if hasattr(self, "_status_base"):
            status.update(self._get_status_text(self._status_base))

        if not table.display:
            return

        view = VIEWS[self.view_index]

        # 1. Update timing table rows
        if hasattr(self, "_state") and hasattr(self, "_drivers") and hasattr(self, "_stints"):
            positions, intervals, last_laps, current_laps = self._state
            # NASA style comment:
            # Invariant: Pre-populates all session driver numbers in positions_full to prevent
            # build_view_rows from excluding drivers who have not yet received any position updates.
            positions_full = {d.driver_number: positions.get(d.driver_number) for d in self._drivers}
            state_full = (positions_full, intervals, last_laps, current_laps)

            rows = build_view_rows(
                state_full,
                self._drivers,
                self._stints,
                view,
                self._styles,
            )
            table.clear(columns=False)
            table.add_rows(rows)

        # 2. Update map markers
        self._draw_map(map_widget)

    def _draw_map(self, map_widget: Static) -> None:
        """Draw the map with its title and its caption. A hidden pane gets no title and no caption."""
        if not (hasattr(self, "_has_map") and self._has_map and hasattr(self, "_markers")):
            return
        outline, projection = self._outline, self._projection
        if outline is None or projection is None:
            # Invariant: _has_map is set only after a successful map build.
            return
        filtered = filter_markers(self._markers, self._state[0], VIEWS[self.view_index])
        map_content = render_map(
            outline,
            filtered,
            projection,
            self._styles,
        )
        map_widget.update(map_content)
        title, subtitle = "", ""
        if map_widget.display:
            title = "Track"
            # Invariant: the time comes from the data-bearing status, so status and map never drift apart.
            # Text keeps a label from the network from being read as markup.
            subtitle = plain_text(live_status.map_caption(getattr(self, "_status_base", ""), self._circuit_label))
        map_widget.border_title = title
        map_widget.border_subtitle = subtitle

    async def _load_replay(self, replay_dir: str) -> tuple[ReplaySession, list[ReplayEvent], list[Any]]:
        """Load the session, merge its events and read the location points.

        Failure Mode: raises ReplayDataError, DataParseError or OSError when the files are absent or corrupt.
        The caller owns the message to the user.
        """
        session = await asyncio.to_thread(load_session, Path(replay_dir))
        events = merge_events(session)
        location_points = await asyncio.to_thread(load_location_all, Path(replay_dir))
        return session, events, location_points

    def _bind_replay_session(
        self,
        session: ReplaySession,
        has_map: bool,
        projection: MapProjection | None,
        outline: tuple[str, ...] | None,
    ) -> None:
        # NASA style comment:
        # Ownership: Binds current replay session metadata and styling contexts to the
        # screen instance so that manual view cycling can re-render the exact same frame.
        self._state = fold_events([])
        self._drivers = session.drivers
        self._stints = session.stints
        self._styles = driver_styles(session.drivers)
        self._circuit_label = session.circuit_name
        self._has_map = has_map
        self._projection = projection
        self._outline = outline
        self._markers = {}

    @work(exclusive=True, group="live-replay")
    async def _replay_worker(self) -> None:
        replay_dir = self.app.config.replay_dir
        status = self.query_one("#live-status", Static)
        table = self.query_one("#live-table", DataTable)
        map_widget = self.query_one("#live-map", Static)

        # NASA style comment:
        # Failure Modes: Catches ReplayDataError, DataParseError, or OSError if files are
        # absent or corrupt, notifying the user and gracefully resetting display states.
        if replay_dir is None:
            # Invariant: the replay worker only starts when config.replay_dir is set.
            return
        try:
            session, events, location_points = await self._load_replay(replay_dir)
        except (ReplayDataError, DataParseError, OSError) as exc:
            self._show_unavailable("Replay unavailable — failed to load replay data.", status, table, map_widget, exc)
            return

        if not events:
            self._show_unavailable("Replay unavailable — replay data contains no events.", status, table, map_widget)
            return

        engine = ReplayEngine(
            events=events,
            speed=self.app.config.replay_speed,
            tick_interval_s=TICK_INTERVAL_S,
            start_at=session.replay_start,
            sleep=self.app.replay_sleep,
        )
        self._init_table(table)
        last_playhead = session.replay_start
        has_map, projection, outline, feed = self._init_map(location_points)
        self._bind_replay_session(session, has_map, projection, outline)
        state = self._state

        async for tick in engine.ticks():
            state = fold_events(tick.events, state)
            self._state = state

            # NASA style comment:
            # Loop Bound: Loop advances monotonically through the ReplayEngine ticks.
            # Invariant: feed cursor advances based on tick playhead without regression.
            if has_map and feed is not None:
                self._markers = feed.advance(tick.playhead)

            if not table.display:
                table.display = True
                if has_map:
                    self._apply_map_layout(table, map_widget)

            speed_str = format_speed(self.app.config.replay_speed)
            self._status_base = f"Replay {speed_str} · {tick.playhead.strftime('%H:%M:%S')} UTC"
            self._refresh_display()
            if self._is_closing():
                return
            last_playhead = tick.playhead

        if last_playhead:
            self._status_base = f"Replay finished · {last_playhead.strftime('%H:%M:%S')} UTC"
            self._refresh_display()

    def _live_worker(self) -> Worker[None]:
        """Start the live worker. FeedLiveScreen overrides this hook, and this base never runs it.

        Invariant: PitwallApp installs FeedLiveScreen as the `live` screen when `config.live` is true. So the base
        screen runs a replay or shows its idle text, and a call of this hook means a wrong screen choice.
        """
        raise NotImplementedError("LiveTimingScreen has no live worker: FeedLiveScreen overrides this hook")
