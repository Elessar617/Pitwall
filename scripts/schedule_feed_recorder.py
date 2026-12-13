#!/usr/bin/env python3
"""Install one launchd job for each F1 session in the next days. Each job starts scripts/record_feed.py.

The session times come from Jolpica (JolpicaClient.get_races). The kinds and the window end come from SESSION_KINDS.
"""

import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

from pitwall.feedsource.sessions import LEAD_S, SESSION_KINDS
from pitwall.models import Race

EXIT_LAUNCHD = 1
EXIT_SCHEDULE = 4
CAFFEINATE = "/usr/bin/caffeinate"
LABEL_PREFIX = "dev.pitwall.feed-recorder"
# A label becomes a file name and a launchctl target, so nothing outside this shape is accepted. The digits are ASCII only.
LABEL_PATTERN = re.compile(r"dev\.pitwall\.feed-recorder\.(?:[0-9]{4}-[0-9]{1,2}-[a-z0-9]+(?:-[a-z0-9]+)*|selftest)")
EARLIEST_SEASON = 1950
LATEST_SEASON = 9999
MAX_ROUND = 99
# A job fires 20 minutes before the start: 5 minutes before the product window opens at start - LEAD_S.
FIRE_EARLY_S = 300
FIRE_LEAD_S = LEAD_S + FIRE_EARLY_S
# launchd needs this long to load a job, so a session that is live now fires at least this far ahead.
MIN_LEAD_S = 60
END_FORMAT = "%Y-%m-%dT%H:%M:%S"


class ScheduleError(Exception):
    """A failure that the command line reports on stderr with its own exit code."""

    exit_code = EXIT_LAUNCHD


class ScheduleReadError(ScheduleError):
    """The schedule could not be read, or it holds two sessions with one label."""

    exit_code = EXIT_SCHEDULE


@dataclass(frozen=True)
class Host:
    """Where the jobs live on one Mac."""

    repo: Path
    agents_dir: Path
    uid: int

    @property
    def python(self) -> Path:
        return self.repo / ".venv" / "bin" / "python"

    @property
    def recorder(self) -> Path:
        return self.repo / "scripts" / "record_feed.py"

    @property
    def feed_dir(self) -> Path:
        return self.repo / "data" / "live-validation" / "feed"

    @property
    def log_dir(self) -> Path:
        return self.feed_dir / "logs"

    @property
    def domain(self) -> str:
        return f"gui/{self.uid}"

    def plist_path(self, label: str) -> Path:
        return self.agents_dir / f"{label}.plist"


@dataclass(frozen=True)
class Job:
    """One recorder run that launchd starts. `folder` is the name of the output folder below the feed folder."""

    label: str
    session: str
    season: int | None
    round: int | None
    fire_at: datetime
    end_at: datetime
    folder: str

    @property
    def end_text(self) -> str:
        return self.end_at.strftime(END_FORMAT)


def floor_minute(moment: datetime) -> datetime:
    return moment.replace(second=0, microsecond=0)


def ceil_minute(moment: datetime) -> datetime:
    floor = floor_minute(moment)
    return floor if floor == moment else floor + timedelta(minutes=1)


def slug(label: str) -> str:
    """The label of a session kind in lower case, with a dash for each space."""
    return label.lower().replace(" ", "-")


def _numbers_fit(race: Race) -> bool:
    return EARLIEST_SEASON <= race.season <= LATEST_SEASON and 1 <= race.round <= MAX_ROUND


def _race_jobs(race: Race, soonest: datetime, horizon: datetime) -> list[Job]:
    """The jobs of one race. A kind with no start gives none. Bound: one pass over the kinds of SESSION_KINDS."""
    jobs = []
    for kind in SESSION_KINDS:
        start = getattr(race, kind.field)
        if start is None:
            continue
        start = start.astimezone(UTC)
        end = start + timedelta(seconds=kind.run_s + kind.trail_s)
        # A job that could only fire at or after its end would record nothing, so it is not planned.
        if start > horizon or soonest >= end:
            continue
        name = slug(kind.label)
        fire = max(floor_minute(start - timedelta(seconds=FIRE_LEAD_S)), soonest)
        label = f"{LABEL_PREFIX}.{race.season}-{race.round}-{name}"
        jobs.append(Job(label, kind.label, race.season, race.round, fire, end, f"{start:%Y-%m-%d}-{name}"))
    return jobs


def plan_jobs(races: Sequence[Race], now: datetime, days: int) -> list[Job]:
    """One job for each session that starts in the window or is live now, in order of fire time, then label.

    Bound: one pass over the races, at most 200 for two seasons. A race with a number that no label can hold is skipped
    with one stderr line. Raise ScheduleReadError when two sessions give one label, because they would replace each other.
    """
    horizon = now + timedelta(days=days)
    soonest = ceil_minute(now + timedelta(seconds=MIN_LEAD_S))
    planned: dict[str, Job] = {}
    for race in races:
        if not _numbers_fit(race):
            print(
                f"schedule_feed_recorder: skipping a race with the season {race.season} and the round {race.round}: out of range",
                file=sys.stderr,
            )
            continue
        for job in _race_jobs(race, soonest, horizon):
            if job.label in planned:
                raise ScheduleReadError(f"the schedule gives the job {job.label} twice")  # noqa: TRY003 - names the job
            planned[job.label] = job
    return sorted(planned.values(), key=lambda job: (job.fire_at, job.label))


def calendar_interval(fire_at: datetime, tz: tzinfo | None = None) -> dict[str, int]:
    """The launchd start time. launchd reads it as local wall-clock time, so the date of the fire time sets the offset."""
    local = fire_at.astimezone(tz)
    return {"Month": local.month, "Day": local.day, "Hour": local.hour, "Minute": local.minute}


def build_plist(job: Job, host: Host, tz: tzinfo | None = None) -> dict[str, Any]:
    """The property list of one job. The program is the recorder, which removes the job at its end."""
    out_dir = host.feed_dir / job.folder
    return {
        "Label": job.label,
        "ProgramArguments": [
            CAFFEINATE,
            "-is",
            str(host.python),
            "-I",
            str(host.recorder),
            str(out_dir),
            job.end_text,
            "--remove-job",
            job.label,
        ],
        "StartCalendarInterval": calendar_interval(job.fire_at, tz),
        "WorkingDirectory": str(host.repo),
        "StandardOutPath": str(host.log_dir / f"{job.label}.out.log"),
        "StandardErrorPath": str(host.log_dir / f"{job.label}.err.log"),
        "KeepAlive": False,
        "LaunchOnlyOnce": True,
    }
