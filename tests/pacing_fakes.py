"""Shared fakes for the request-pacing tests: one fake clock, and a recording transport."""

from collections.abc import Callable

import httpx
from conftest import wrap_transport

TOKEN_URL = "https://api.openf1.org/token"  # noqa: S105 - the address of the token endpoint, not a secret
NO_ROUTE = "no route"
CONNECTION_REFUSED = "connection refused"
SECRET_PASSWORD = "pw-SECRET-1"  # noqa: S105 - made-up test value
SECRET_TOKEN = "tok-SECRET-2"  # noqa: S105 - made-up test value


class FakeClock:
    """A clock that tests move by hand. Its sleep moves it too, and records each wait."""

    def __init__(self, now: float = 0.0) -> None:
        self.now = now
        self.waits: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.now += seconds

    async def frozen_sleep(self, seconds: float) -> None:
        self.waits.append(seconds)


def token_answer(token: str = SECRET_TOKEN, **extra: object) -> httpx.Response:
    body: dict[str, object] = {"access_token": token, "token_type": "bearer", "expires_in": "3600"}
    body.update(extra)
    return httpx.Response(200, json=body)


class Recorder:
    """Wraps a handler. Keeps every request with the clock reading at its start."""

    def __init__(self, handler: Callable[[httpx.Request], httpx.Response], clock: FakeClock | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self.starts: list[float] = []
        self.ends: list[float] = []
        self._handler = handler
        self._clock = clock
        self.transport = wrap_transport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.starts.append(self._clock() if self._clock else 0.0)
        response = self._handler(request)
        if self._clock:
            self.ends.append(self._clock())
        return response

    @property
    def posts(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == "POST"]

    @property
    def gets(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == "GET"]


def data_or_token(token: str = SECRET_TOKEN) -> Callable[[httpx.Request], httpx.Response]:
    """Answer the token path with a token and every data path with an empty 200 list."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return token_answer(token)
        return httpx.Response(200, json=[])

    return handler


DRIVER_ROW = {"driver_number": 1, "name_acronym": "VER", "full_name": "Max Verstappen", "team_name": "Red Bull"}


def stream_name(request: httpx.Request) -> str:
    """The last path segment of a request: 'drivers', 'position', 'token', and so on."""
    return request.url.path.rstrip("/").rsplit("/", 1)[-1]


def window_maximum(times: list[float], width: float) -> int:
    """Most requests inside any closed window [a, a + width]. Windows start at a request time."""
    ordered = sorted(times)
    best = 0
    for i, start in enumerate(ordered):
        count = sum(1 for t in ordered[i:] if t <= start + width)
        best = max(best, count)
    return best
