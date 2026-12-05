"""Shared fakes for the live-screen tests: a gated sleep and a wait loop."""

import asyncio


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
