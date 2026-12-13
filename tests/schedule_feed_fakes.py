"""Fakes of the feed recorder scheduler tests: a fixed clock and zone, a race maker and the guard against the real world."""

import os
import socket
import subprocess
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from pitwall.models import Circuit, Race

# The fixed clock of a test, and the fixed zone (UTC+4, no daylight saving). A test that needs more says so.
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
TZ = timezone(timedelta(hours=4))
# A race start that lies past each window of a test, so a kind that a test leaves out gives no job.
FAR = datetime(2030, 1, 1, tzinfo=UTC)
STUB_CIRCUIT = Circuit("stub", "https://example.invalid/stub", "Stub Circuit", 0.0, 0.0, "Stub", "Stubland")


def at(day: int, hour: int, minute: int = 0, second: int = 0, month: int = 12) -> datetime:
    """A UTC time of 2026."""
    return datetime(2026, month, day, hour, minute, second, tzinfo=UTC)


def make_race(season: int = 2026, round_number: int = 23, name: str = "Stub Grand Prix", **starts: datetime) -> Race:
    """A race with the given session starts. A session that the call leaves out is None. The race start is FAR."""
    fields: dict[str, datetime | None] = {
        "fp1": None,
        "fp2": None,
        "fp3": None,
        "qualifying": None,
        "sprint": None,
        "sprint_qualifying": None,
        "start": FAR,
    }
    fields.update(starts)
    return Race(
        season=season,
        round=round_number,
        url="https://example.invalid/race",
        race_name=name,
        circuit=STUB_CIRCUIT,
        **fields,
    )


def abu_dhabi_weekend() -> Race:
    """The race weekend of the SPEC examples (season 2026, round 23)."""
    return make_race(fp1=at(4, 9, 30), fp2=at(4, 13), fp3=at(5, 10, 30), qualifying=at(5, 14), start=at(6, 13))


def _refuse(name: str):
    def refuse(*args: object, **kwargs: object) -> None:
        pytest.fail(f"a test reached the real world through {name}")

    return refuse


@pytest.fixture
def no_real_world(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Give the test an empty home folder, and fail it when a command path starts a program or opens a connection."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(subprocess, "run", _refuse("subprocess.run"))
    monkeypatch.setattr(subprocess, "Popen", _refuse("subprocess.Popen"))
    monkeypatch.setattr(os, "system", _refuse("os.system"))
    monkeypatch.setattr(socket.socket, "connect", _refuse("socket.socket.connect"))
    return home
