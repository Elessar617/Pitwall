"""Helpers for the live timing tests: a gate that steps the replay sleep and a fake live OpenF1 server."""

import asyncio
import json

import httpx


# Gate helper
class SleepGate:
    def __init__(self):
        self.queue = asyncio.Queue()
        self.history = []

    async def sleep(self, seconds: float):
        self.history.append(seconds)
        await self.queue.get()
        self.queue.task_done()

    def release(self):
        self.queue.put_nowait(True)


def build_live_handler(
    excerpt_dir, recorded_requests, sessions_gate=None, streams_404_after_tick0=True, fail_streams=False
):
    # Mock sessions API response
    mock_session = [
        {
            "session_key": 11291,
            "meeting_key": 1285,
            "session_name": "Race",
            "session_type": "Race",
            "date_start": "2026-05-24T19:00:00+00:00",
            "date_end": "2026-05-24T21:00:00+00:00",
            "circuit_short_name": "Montreal",
        }
    ]

    seen_streams = set()

    async def handler(request: httpx.Request) -> httpx.Response:
        recorded_requests.append(request)
        url_str = str(request.url)

        if "sessions" in url_str:
            if sessions_gate is not None:
                await sessions_gate.wait()
            return httpx.Response(200, json=mock_session)

        if fail_streams:
            raise httpx.ConnectError("OpenF1 API connection error")  # noqa: TRY003 - the fake transport copies the text of a real connect failure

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
                if streams_404_after_tick0 and key in seen_streams:
                    return httpx.Response(404, json=[])
                seen_streams.add(key)

                filepath = excerpt_dir / filename
                with open(filepath, encoding="utf-8") as f:
                    data = json.load(f)
                return httpx.Response(200, json=data)

        return httpx.Response(404, json={"error": "not found"})

    return handler
