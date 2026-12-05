"""Helper for the live timing tests: a gate that steps the replay sleep."""

import asyncio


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
