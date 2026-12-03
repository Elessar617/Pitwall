"""Helpers for the LiveSource tests: a sleep gate, a mock session and a mock excerpt server."""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx

from pitwall.openf1.models import (
    Session,
)


class MockSleepGate:
    """A gate-stepped sleep manager for deterministic testing."""

    def __init__(self):
        self.sleeps = []

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        # Yield control but do not block test execution
        await asyncio.sleep(0.001)


def get_mock_session() -> Session:
    """Return the mock session record as a Session object."""
    return Session(
        session_key=11291,
        meeting_key=1285,
        session_name="Race",
        date_start=datetime(2026, 5, 24, 19, 0, 0, tzinfo=UTC),
        date_end=datetime(2026, 5, 24, 21, 0, 0, tzinfo=UTC),
    )


def build_excerpt_handler(excerpt_dir: Path, recorded_requests: list[httpx.Request]):
    """Build a mock transport handler that serves excerpt files and records requests."""

    def handler(request: httpx.Request) -> httpx.Response:
        recorded_requests.append(request)
        url_str = str(request.url)

        if "sessions" in url_str:
            return httpx.Response(
                200,
                json=[
                    {
                        "session_key": 11291,
                        "meeting_key": 1285,
                        "session_name": "Race",
                        "session_type": "Race",
                        "date_start": "2026-05-24T19:00:00+00:00",
                        "date_end": "2026-05-24T21:00:00+00:00",
                        "circuit_short_name": "Montreal",
                    }
                ],
            )

        # Map query streams to file names
        mapping = {
            "drivers": "drivers.json",
            "stints": "stints.json",
            "position": "position.json",
            "intervals": "intervals.json",
            "laps": "laps.json",
            "pit": "pit.json",
            "race_control": "race_control.json",
            "location": "location.json",
        }

        for key, filename in mapping.items():
            if key in url_str:
                filepath = excerpt_dir / filename
                with open(filepath, encoding="utf-8") as f:
                    data = json.load(f)
                return httpx.Response(200, json=data)

        return httpx.Response(404, json={"error": "not found"})

    return handler
