"""Fakes of the feed recorder tests: a clock, a wait, a mock feed server and a run helper that tests share."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import record_feed

END_TEXT = "2026-12-06T16:30:00"


END = datetime(2026, 12, 6, 16, 30, tzinfo=UTC)


class FakeClock:
    """The wall clock of a run. It moves only when a test or a fake wait moves it."""

    def __init__(self, moment: datetime) -> None:
        self.moment = moment

    def now(self) -> datetime:
        return self.moment

    def advance(self, seconds: float) -> None:
        self.moment += timedelta(seconds=seconds)


class Waits:
    """A fake wait that records each request and moves the clock by a rule of the test."""

    def __init__(
        self, clock: FakeClock, *, jump_to_end_after: int | None = None, first_to: datetime | None = None
    ) -> None:
        self.clock = clock
        self.seen: list[float] = []
        self._jump_after = jump_to_end_after
        self._first_to = first_to

    async def __call__(self, seconds: float) -> None:
        self.seen.append(seconds)
        if self._first_to is not None and len(self.seen) == 1:
            self.clock.moment = self._first_to
        elif self._jump_after is not None and len(self.seen) >= self._jump_after:
            self.clock.moment = END
        else:
            self.clock.advance(seconds)


def record(topic: str, n: int) -> str:
    return json.dumps(
        {"type": 1, "target": "feed", "arguments": [topic, {"n": n}, "2026-12-06T12:00:00Z"]}, separators=(",", ":")
    )


def data_line(*records: str) -> bytes:
    return b"data:" + "".join(text + "\x1e" for text in records).encode() + b"\n"


class Stream(httpx.AsyncByteStream):
    """The body of one connection: the bytes, then the end of the stream or a wait for ever."""

    def __init__(self, body: bytes, hang: bool) -> None:
        self.body, self.hang = body, hang

    async def __aiter__(self):
        if self.body:
            yield self.body
        if self.hang:
            await asyncio.Event().wait()


class Server:
    """A fake feed. Connection k answers by `plans[k]`: a status for the negotiate, a body and a flag that hangs.

    `negotiate_answers[k]` replaces the JSON answer of the negotiate of connection k. `stream_status` is the status
    of each stream request. `stream_ids` and `post_ids` hold the `id` query value of each stream request and each post.
    """

    def __init__(
        self,
        *plans: tuple[int, bytes, bool],
        negotiate_answers: tuple[object, ...] = (),
        connection_id: str = "tok",
        stream_status: int = 200,
    ) -> None:
        self.plans = list(plans)
        self.negotiate_answers = negotiate_answers
        self.connection_id = connection_id
        self.stream_status = stream_status
        self.negotiates = 0
        self.posts: list[bytes] = []
        self.stream_ids: list[str | None] = []
        self.post_ids: list[str | None] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("negotiate"):
            self.negotiates += 1
            status, _, _ = self._plan()
            return httpx.Response(status, content=json.dumps(self._answer()).encode())
        if request.method == "GET":
            _, body, hang = self._plan()
            self.stream_ids.append(request.url.params.get("id"))
            return httpx.Response(self.stream_status, stream=Stream(body, hang))
        self.posts.append(request.content)
        self.post_ids.append(request.url.params.get("id"))
        return httpx.Response(200)

    def _answer(self) -> object:
        if self.negotiates <= len(self.negotiate_answers):
            return self.negotiate_answers[self.negotiates - 1]
        return {"connectionToken": self.connection_id}

    def _plan(self) -> tuple[int, bytes, bool]:
        return self.plans[min(self.negotiates, len(self.plans)) - 1]


def make_env(server: Server, clock: FakeClock, waits: Waits) -> record_feed.Env:
    return record_feed.Env(transport=server.transport(), now=clock.now, sleep=waits)


def summary(out_dir: Path) -> dict:
    return json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))


async def run(tmp_path: Path, server: Server, start: datetime, waits_kwargs: dict | None = None) -> tuple[int, Waits]:
    clock = FakeClock(start)
    waits = Waits(clock, **(waits_kwargs or {}))
    code = await record_feed.main(tmp_path, END_TEXT, make_env(server, clock, waits))
    return code, waits
