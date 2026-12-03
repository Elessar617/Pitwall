import asyncio
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

REQUEST_LIMIT_PER_SECOND = 3
REQUEST_LIMIT_PER_MINUTE = 30
# Extra gap that covers a request the client gave up (timeout or cancel) but that still reaches the server late.
PACE_MARGIN_S = 0.25
_SECOND_GAP_S = 1.0 + PACE_MARGIN_S
_MINUTE_GAP_S = 60.0 + PACE_MARGIN_S


class RequestPacer:
    """One request budget for a whole process.

    The pacer measures from the END of each request and runs one request at a
    time. A request is therefore sent at or after its planned start and ends
    before the next one starts. So the server sees at most 3 requests in any
    closed 1 s window and at most 30 in any closed 60 s window, for any
    network delay. The history keeps the last 30 end times only (bounded).
    One pacer serves one event loop.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._ends: deque[float] = deque(maxlen=REQUEST_LIMIT_PER_MINUTE)
        self._lock = asyncio.Lock()

    @property
    def clock(self) -> Callable[[], float]:
        return self._clock

    @property
    def history(self) -> tuple[float, ...]:
        return tuple(self._ends)

    def next_start(self, now: float) -> float:
        """Earliest time at which the next request may start. Pure."""
        ends = self._ends
        start = now
        if len(ends) >= 1:
            start = max(start, ends[-1])
        if len(ends) >= REQUEST_LIMIT_PER_SECOND:
            start = max(start, ends[-REQUEST_LIMIT_PER_SECOND] + _SECOND_GAP_S)
        if len(ends) >= REQUEST_LIMIT_PER_MINUTE:
            start = max(start, ends[-REQUEST_LIMIT_PER_MINUTE] + _MINUTE_GAP_S)
        return start

    def record_end(self, at: float) -> None:
        self._ends.append(at)

    @asynccontextmanager
    async def slot(self, sleep: Callable[[float], Awaitable[None]]) -> AsyncIterator[None]:
        """Hold the budget for one HTTP request.

        Waits once, through the given sleep, until next_start. A cancel during
        the wait records nothing. An error or a cancel during the request
        still records the end and frees the lock. The recorded end is never
        earlier than the planned start, so a sleep that does not advance the
        clock cannot break the rule. The lock is not reentrant: never open a
        slot inside a slot.
        """
        async with self._lock:
            now = self._clock()
            start = self.next_start(now)
            if start > now:
                await sleep(start - now)
            try:
                yield
            finally:
                self.record_end(max(start, self._clock()))
