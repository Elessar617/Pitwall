"""Shared fakes for the feed-source and live-feed screen tests. No test here opens a socket or reads data/."""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from pitwall.f1feed import DEFAULT_TOPICS, FeedState
from pitwall.f1feed.merge import start_state
from pitwall.models import Circuit, Race

FIXTURE = Path(__file__).parent / "fixtures" / "f1feed" / "practice-2-trimmed.txt"


def fixture_records() -> list[dict[str, Any]]:
    """Return the records of the Practice 2 fixture, one for each line."""
    return [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines()]


def fixture_snapshot_state() -> FeedState:
    """Return the state that the snapshot of the fixture gives (record 2), before any change."""
    return start_state(fixture_records()[1]["result"], DEFAULT_TOPICS)


def state_of(**topics: Any) -> FeedState:
    """Return a state that holds the given topics, all subscribed."""
    return FeedState(topics=topics, subscribed=frozenset(topics))


def _driver(number: str, tla: str, name: str, team: str, colour: str) -> dict[str, Any]:
    return {"RacingNumber": number, "Tla": tla, "FullName": name, "TeamName": team, "TeamColour": colour}


def _line(position: str, laps: int, pits: int, last: str, gap: str, interval: str) -> dict[str, Any]:
    return {
        "Position": position,
        "NumberOfLaps": laps,
        "NumberOfPitStops": pits,
        "LastLapTime": {"Value": last},
        "GapToLeader": gap,
        "IntervalToPositionAhead": {"Value": interval},
    }


def race_state() -> FeedState:
    """Return a hand-made race state: 3 drivers, a lapped car, and the race field names of FastF1."""
    return state_of(
        SessionInfo={"Type": "Race", "Name": "Race", "Meeting": {"Circuit": {"ShortName": "Yas Marina Circuit"}}},
        DriverList={
            "1": _driver("1", "NOR", "Lando NORRIS", "McLaren", "F47600"),
            "3": _driver("3", "VER", "Max VERSTAPPEN", "Red Bull Racing", "4781D7"),
            "63": _driver("63", "RUS", "George RUSSELL", "Mercedes", "00D7B6"),
        },
        TimingData={
            "Lines": {
                "1": _line("1", 12, 1, "1:31.250", "", ""),
                "3": _line("2", 12, 1, "1:31.900", "+3.500", "+3.500"),
                "63": _line("3", 11, 2, "1:33.000", "1 LAP", "+12.100"),
            }
        },
        TimingAppData={
            "Lines": {
                "1": {"Stints": [{"Compound": "MEDIUM", "TotalLaps": 8, "StartLaps": 0}]},
                "3": {"Stints": [{"Compound": "HARD", "TotalLaps": 12, "StartLaps": 0}]},
                "63": {"Stints": [{"Compound": "SOFT", "TotalLaps": 11, "StartLaps": 0}]},
            }
        },
        RaceControlMessages={
            "Messages": [{"Utc": "2026-12-06T13:05:10", "Category": "Flag", "Flag": "GREEN", "Message": "GREEN FLAG"}]
        },
    )


def make_race(
    *, start: datetime, race_name: str = "Abu Dhabi Grand Prix", sessions: dict[str, datetime] | None = None
) -> Race:
    """Return a Race that starts at `start`. `sessions` names the other session times (fp1, qualifying and so on)."""
    circuit = Circuit("yas_marina", "", "Yas Marina Circuit", 24.47, 54.6, "Abu Dhabi", "UAE")
    times = {"fp1": None, "fp2": None, "fp3": None, "qualifying": None, "sprint": None, "sprint_qualifying": None}
    times.update(sessions or {})
    return Race(
        2026,
        24,
        "",
        race_name,
        circuit,
        start,
        fp1=times["fp1"],
        fp2=times["fp2"],
        fp3=times["fp3"],
        qualifying=times["qualifying"],
        sprint=times["sprint"],
        sprint_qualifying=times["sprint_qualifying"],
    )
