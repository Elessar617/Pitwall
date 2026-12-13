"""Every fixed text that the Live screen shows for the free feed. Pure: no Textual import."""

import math
from collections.abc import Callable
from datetime import UTC, datetime

from pitwall.f1feed import FeedDroppedError, FeedError, FeedProtocolError, FeedRefusedError, FeedTooLargeError
from pitwall.textsafe import without_format

CONNECTING = "Connecting to live session…"
WAITING = "Live: {session_name} — waiting for data…"
RESTARTING = "Live: the feed sent data that Pitwall cannot read. Restarting with a new snapshot ({n} of {m})."
STOP_PROTOCOL = "Live stopped — the feed keeps sending data that Pitwall cannot read. F1 may have changed the feed."
STOP_REFUSED = "Live stopped — {exc}"
STOP_TOO_LARGE = "Live stopped — the feed sent more data than Pitwall accepts."
STOP_DROPPED = (
    "Live stopped — Pitwall lost the feed connection too many times. Leave and open the Live screen again to retry."
)
NO_SCHEDULE = "Live unavailable — could not load the season schedule."
NO_SESSION = "Live unavailable — no upcoming session in the season schedule."
UPCOMING = "Live: {label} ({race_name}) has not started — begins {start} UTC."
MAP_TITLE_ESTIMATED = "Track · positions estimated"
MAP_NO_CIRCUIT = "No estimated map. Pitwall has no data for this circuit."
MAP_LAYOUT = "No estimated map. The feed does not show the mini-sector layout that Pitwall has for this circuit."
MAP_BAD_DATA = "No estimated map. The circuit data in Pitwall is not valid."

# An age of this many seconds or more adds the word "stale" to the data status.
STALE_AFTER_S = 120
_MINUTE_S = 60
_HOUR_S = 3_600
# An age of this many hours or more shows as `over 99 h`, so the age text is at most 11 cells wide.
_MAX_AGE_HOURS = 99
# The status line is built to fit one row of this many cells, the width of the narrowest supported terminal.
STATUS_ROW_CELLS = 80
# A session name wider than this many display cells is cut. A cut name keeps fewer cells than this, then `…`.
STATUS_NAME_CELLS = 21

# The text of a stop for each error type. Each error has a fixed text (iteration 22), so `{exc}` is safe to show.
_STOP_TEXTS: dict[type[FeedError], Callable[[FeedError], str]] = {
    FeedProtocolError: lambda exc: STOP_PROTOCOL,
    FeedRefusedError: lambda exc: STOP_REFUSED.format(exc=exc),
    FeedTooLargeError: lambda exc: STOP_TOO_LARGE,
    FeedDroppedError: lambda exc: STOP_DROPPED,
}


def notice_for(exc: FeedError) -> str:
    """Return the fixed stop text of a feed error. Raise TypeError for an error that the table does not name."""
    for error_type, text_of in _STOP_TEXTS.items():
        if isinstance(exc, error_type):
            return text_of(exc)
    raise TypeError(type(exc).__name__)


def format_age(seconds: float) -> str:
    """Return an age as `{s} s`, `{m} min {ss} s`, `{h} h {mm} min` or `over 99 h`. A negative or non-finite age is `0 s`."""
    if not math.isfinite(seconds) or seconds < 0:
        return "0 s"
    whole = int(seconds)
    if whole >= (_MAX_AGE_HOURS + 1) * _HOUR_S:
        return f"over {_MAX_AGE_HOURS} h"
    if whole < _MINUTE_S:
        return f"{whole} s"
    if whole < _HOUR_S:
        return f"{whole // _MINUTE_S} min {whole % _MINUTE_S:02d} s"
    return f"{whole // _HOUR_S} h {whole % _HOUR_S // _MINUTE_S:02d} min"


def _clock_text(moment: datetime) -> str:
    """Return the UTC clock of a moment. A moment that has no UTC clock (year 9999 with an offset) gives `--:--:--`."""
    try:
        return f"{moment.astimezone(UTC):%H:%M:%S}"
    except OverflowError:
        return "--:--:--"


# Code points that every Unicode table of Rich counts as 1 cell: printable ASCII and U+00A0 to U+02FF.
_NARROW_RANGES = ((0x20, 0x7E), (0xA0, 0x2FF))


def _cells(char: str) -> int:
    """Return the display cells of one character for the cut: 1 inside _NARROW_RANGES, else 2.

    Invariant: Rich gives at most 2 cells to one character, and a variation selector (U+FE0F) adds at most 1 cell
    and U+200D adds none. So this count is never below the count of Rich, for each Unicode table of Rich. The package
    keeps `rich` out, so the count is local and a test compares it with Rich.
    """
    code = ord(char)
    return 1 if any(low <= code <= high for low, high in _NARROW_RANGES) else 2


def _cut_name(name: str, cells: int) -> str:
    """Return the name when it fits `cells` cells. Else keep its first characters below that width, then `…`."""
    if sum(_cells(char) for char in name) <= cells:
        return name
    kept: list[str] = []
    width = 0
    # Bound: one pass over the name, which holds at most 64 characters.
    for char in name:
        width += _cells(char)
        if width >= cells:
            break
        kept.append(char)
    return "".join(kept) + "…"


def _view_suffix(core_cells: int, view_label: str | None) -> str:
    """Return the text of the view that follows the line: the full form, or the short form when the full one is too wide."""
    if not view_label:
        return ""
    full = f" · view: {view_label}"
    return full if core_cells + len(full) <= STATUS_ROW_CELLS else f" · {view_label}"


def data_status(data_head: datetime, age_s: float, session: str | None = None, view_label: str | None = None) -> str:
    """Return the status line of a live session, at most STATUS_ROW_CELLS cells wide. It starts with `Live · `.

    The line is the clock, the age, then the session name, then ` · stale` at an age of STALE_AFTER_S or more, then the
    view. The view and `stale` keep their text, and the name gives way: it is cut to the cells that remain (at most
    STATUS_NAME_CELLS), and a name with no room of 2 cells or more is left out. A view that does not fit in full
    loses the word `view:`. The name has no format character and one space between words.
    """
    head = f"Live · data to {_clock_text(data_head)} UTC · last change {format_age(age_s)} ago"
    tail = " · stale" if age_s >= STALE_AFTER_S else ""
    view = _view_suffix(len(head) + len(tail), view_label)
    name = " ".join(without_format(session or "").split())
    room = min(STATUS_NAME_CELLS, STATUS_ROW_CELLS - len(head) - len(tail) - len(view) - len(" · "))
    shown = f" · {_cut_name(name, room)}" if name and room >= 2 else ""
    return f"{head}{shown}{tail}{view}"
