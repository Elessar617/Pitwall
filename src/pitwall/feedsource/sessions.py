"""Pick the session that the Live screen follows, from the season schedule. Pure functions, no I/O."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from pitwall.models import Race

# The feed starts before the session. The window opens this long before the start time.
LEAD_S = 900


@dataclass(frozen=True)
class _SessionKind:
    """A session of a race weekend: the field of Race that holds its start, its label, its run time and its trail."""

    field: str
    label: str
    run_s: int
    trail_s: int


# The window of a session is [start - LEAD_S, start + run_s + trail_s]. The trail covers a late finish.
# `is_open` runs once at connect and the feed has no status topic, so a long trail is the only margin for a late finish.
SESSION_KINDS = (
    _SessionKind("fp1", "Practice 1", 3_600, 3_600),
    _SessionKind("fp2", "Practice 2", 3_600, 3_600),
    _SessionKind("fp3", "Practice 3", 3_600, 3_600),
    _SessionKind("sprint_qualifying", "Sprint Qualifying", 2_700, 3_600),
    _SessionKind("sprint", "Sprint", 3_600, 3_600),
    _SessionKind("qualifying", "Qualifying", 3_600, 3_600),
    _SessionKind("start", "Race", 10_800, 1_800),
)


@dataclass(frozen=True)
class SessionChoice:
    """The session that the screen follows. `state` is "none" when the schedule has no session to follow."""

    state: Literal["open", "upcoming", "none"]
    label: str | None
    race_name: str | None
    start: datetime | None


@dataclass(frozen=True)
class _Candidate:
    kind: _SessionKind
    race: Race
    start: datetime

    def is_open(self, now: datetime) -> bool:
        lower = self.start - timedelta(seconds=LEAD_S)
        upper = self.start + timedelta(seconds=self.kind.run_s + self.kind.trail_s)
        return lower <= now <= upper

    def choice(self, state: Literal["open", "upcoming"]) -> SessionChoice:
        return SessionChoice(state, self.kind.label, self.race.race_name, self.start)


def _candidates(races: Sequence[Race]) -> list[_Candidate]:
    # Bound: one pass for each race and each of the 7 session kinds of the finite schedule.
    found = []
    for race in races:
        for kind in SESSION_KINDS:
            start = getattr(race, kind.field)
            if start is not None:
                found.append(_Candidate(kind, race, start))
    return found


def choose_session(races: Sequence[Race], now: datetime) -> SessionChoice:
    """Return the open session (the later start wins), else the nearest later session, else "none"."""
    candidates = _candidates(races)
    open_now = [c for c in candidates if c.is_open(now)]
    if open_now:
        return max(open_now, key=lambda c: c.start).choice("open")
    later = [c for c in candidates if c.start > now]
    if later:
        return min(later, key=lambda c: c.start).choice("upcoming")
    return SessionChoice("none", None, None, None)
