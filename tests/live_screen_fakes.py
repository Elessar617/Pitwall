"""Shared fakes for the live-screen tests: an excerpt-backed OpenF1 server, a gated sleep, and a wait loop."""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
from conftest import no_wait, wrap_transport

from pitwall.app import PitwallApp
from pitwall.config import AppConfig

NOW = datetime(2026, 5, 24, 20, 33, 0, tzinfo=UTC)
SESSION_ROW = {
    "session_key": 11291,
    "meeting_key": 1285,
    "session_name": "Race",
    "session_type": "Race",
    "date_start": "2026-05-24T19:00:00+00:00",
    "date_end": "2026-05-24T21:00:00+00:00",
}
DRIVER_ROW = {"driver_number": 1, "name_acronym": "VER", "full_name": "Max Verstappen", "team_name": "Red Bull"}
STREAM_FILES = {
    "drivers": "drivers.json",
    "stints": "stints.json",
    "position": "position.json",
    "intervals": "intervals.json",
    "laps": "laps.json",
    "pit": "pit.json",
    "race_control": "race_control.json",
    "location": "location.json",
}


class WaitTimeoutError(AssertionError):
    """A wait loop ran out of pauses before its condition held."""


class SleepGate:
    """A replay sleep that blocks until the test releases it. `history` lists each requested wait."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[bool] = asyncio.Queue()
        self.history: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.history.append(seconds)
        await self.queue.get()
        self.queue.task_done()

    def release(self, count: int = 1) -> None:
        for _ in range(count):
            self.queue.put_nowait(True)


async def wait_until(pilot, predicate, what: str) -> None:
    for _ in range(300):
        if predicate():
            return
        await pilot.pause()
    raise WaitTimeoutError(what)


class OpenF1Server:
    """Answers like OpenF1 from the excerpt files. Tests change its public fields to inject faults."""

    def __init__(self, excerpt_dir: Path, session_row: dict | None = None) -> None:
        self.excerpt_dir = excerpt_dir
        self.session_row = session_row or dict(SESSION_ROW)
        self.requests: list[httpx.Request] = []
        self.token_statuses: list[int] = [200]
        self.token_calls = 0
        self.sessions_statuses: list[int] = [200]
        self.sessions_calls = 0
        self.sessions_gate: asyncio.Event | None = None
        self.data_status: int | None = None
        self.empty_drivers_calls = 0
        self.drivers_calls = 0
        self.network_error_on: str | None = None
        self._seen: set[str] = set()

    def serve_streams_again(self) -> None:
        """Forget which streams were served, so the excerpt rows come back as for a new session."""
        self._seen.clear()

    def count(self, name: str) -> int:
        return sum(1 for r in self.requests if r.url.path.rstrip("/").endswith(f"/{name}"))

    @property
    def posts(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == "POST"]

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.method == "POST":
            return self._token_answer()
        name = request.url.path.rstrip("/").rsplit("/", 1)[-1]
        if name == "sessions":
            return await self._sessions_answer()
        if self.network_error_on in (name, "all"):
            raise httpx.ConnectError(self.network_error_on)
        if self.data_status is not None:
            return httpx.Response(self.data_status, json={})
        return self._stream_answer(name)

    def _token_answer(self) -> httpx.Response:
        status = self.token_statuses[min(self.token_calls, len(self.token_statuses) - 1)]
        self.token_calls += 1
        if status == 200:
            return httpx.Response(200, json={"access_token": "tok-SECRET-2", "expires_in": "3600"})
        if status == -200:
            return httpx.Response(200, content=b"not json")
        return httpx.Response(status, json={})

    async def _sessions_answer(self) -> httpx.Response:
        if self.network_error_on in ("sessions", "all"):
            raise httpx.ConnectError(self.network_error_on)
        if self.sessions_gate is not None:
            await self.sessions_gate.wait()
        status = self.sessions_statuses[min(self.sessions_calls, len(self.sessions_statuses) - 1)]
        self.sessions_calls += 1
        if status != 200:
            return httpx.Response(status, json={})
        return httpx.Response(200, json=[self.session_row])

    def _stream_answer(self, name: str) -> httpx.Response:
        if name == "drivers":
            self.drivers_calls += 1
            if self.drivers_calls <= self.empty_drivers_calls:
                return httpx.Response(200, json=[])
            if self.empty_drivers_calls:
                return httpx.Response(200, json=[DRIVER_ROW])
        if name in self._seen:
            return httpx.Response(404, json=[])
        self._seen.add(name)
        filename = STREAM_FILES.get(name)
        if filename is None:
            return httpx.Response(404, json={})
        with open(self.excerpt_dir / filename, encoding="utf-8") as handle:
            return httpx.Response(200, json=json.load(handle))


def build_app(store, server: OpenF1Server, gate: SleepGate, *, creds=None, live: bool = True) -> PitwallApp:
    return PitwallApp(
        config=AppConfig(season=2026, live=live),
        store=store,
        replay_sleep=gate.sleep,
        now=lambda: NOW,
        openf1_transport=wrap_transport(server),
        openf1_sleep=no_wait,
        openf1_credentials=creds,
    )


async def open_live(app: PitwallApp, pilot) -> None:
    await app.workers.wait_for_complete()
    await pilot.pause()
    await pilot.press("l")
    await pilot.pause()
