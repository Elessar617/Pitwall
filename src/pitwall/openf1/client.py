import asyncio
import re
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote

import httpx

from pitwall import __version__
from pitwall.http_cap import read_capped
from pitwall.openf1.auth import OpenF1Credentials
from pitwall.openf1.errors import (
    OpenF1AccessDeniedError,
    OpenF1DataError,
    OpenF1HttpError,
    OpenF1LoginError,
    OpenF1NetworkError,
    OpenF1RateLimitedError,
    OpenF1UnexpectedError,
)
from pitwall.openf1.models import (
    IntervalPoint,
    Lap,
    LocationPoint,
    PitStop,
    PositionUpdate,
    RaceControlMessage,
    Session,
    SessionDriver,
    Stint,
    parse_drivers,
    parse_intervals,
    parse_laps,
    parse_location,
    parse_pit,
    parse_position,
    parse_race_control,
    parse_sessions,
    parse_stints,
)
from pitwall.openf1.pacer import RequestPacer

BASE_URL = "https://api.openf1.org/v1"
TOKEN_URL = "https://api.openf1.org/token"  # noqa: S105 - the address of the token endpoint, not a secret
MAX_RETRIES = 3
# One answer, decoded, has at most this many bytes. The largest real answer has 3216688 bytes (a whole-session intervals answer).
MAX_BODY_BYTES = 16_000_000
# A server value above this cap would stall the live loop. The cap bounds one wait.
RETRY_AFTER_MAX_S = 30.0
TOKEN_RENEW_MARGIN_S = 300.0
DEFAULT_TOKEN_LIFETIME_S = 3600
# A server value above one day is not a plausible lifetime. It gets the default.
MAX_TOKEN_LIFETIME_S = 86400
_RETRY_AFTER_PATTERN = re.compile(r"\d+(\.\d+)?")
_LIFETIME_DIGITS = re.compile(r"[0-9]{1,6}")
_TOKEN_CHARS = re.compile(r"[\x21-\x7e]+")


def build_query(params: dict[str, Any], filters: list[tuple[str, str, Any]] | None = None) -> str:
    """Build URL query string with custom percent-encoding for operators in param names."""
    parts = []
    for k, v in params.items():
        parts.append(f"{k}={quote(str(v), safe=':')}")
    if filters:
        for field, op, val in filters:
            encoded_op = {">": "%3E", "<": "%3C"}.get(op)
            if encoded_op is None:
                raise ValueError(f"Unsupported operator: {op}")  # noqa: TRY003 - the message names the bad operator
            parts.append(f"{field}{encoded_op}{quote(str(val), safe=':')}")
    return "&".join(parts)


def _token_lifetime(raw: Any) -> int:
    """Seconds the token lives. Only an integer from 1 to 86400 counts. Any other value means one hour.

    A numeric string counts when it holds 1 to 6 ASCII digits. A bool, a float and
    any other type give the default. The function never raises.
    """
    value = 0
    if isinstance(raw, int) and not isinstance(raw, bool):
        value = raw
    elif isinstance(raw, str):
        text = raw.strip()
        value = int(text) if _LIFETIME_DIGITS.fullmatch(text) else 0
    return value if 1 <= value <= MAX_TOKEN_LIFETIME_S else DEFAULT_TOKEN_LIFETIME_S


def _parse_token_answer(response: httpx.Response) -> tuple[str, int] | None:
    """Return (token, lifetime) for a usable 200 answer, else None.

    A token is usable when it is a str of visible ASCII (U+0021 to U+007E) only.
    The function raises nothing, also for a body nested past the recursion limit,
    so a caller frame never holds a refused token when it raises the login error.
    """
    try:
        body = response.json()
    except (ValueError, RecursionError):
        return None
    token = body.get("access_token") if isinstance(body, dict) else None
    if not isinstance(token, str) or not _TOKEN_CHARS.fullmatch(token):
        return None
    return token, _token_lifetime(body.get("expires_in"))


class _BodyTooLarge(Exception):
    """An answer passed MAX_BODY_BYTES. It holds no data, so no frame and no text can show the body."""


async def _contained(call: Callable[[], Awaitable[httpx.Response]]) -> httpx.Response:
    """Run one HTTP call. Map every error to an OpenF1Error with no cause and no context.

    A crash output prints each frame with its locals, and it prints each cause and context.
    The frames of httpx hold the login form and the bearer header. So the new error is raised
    after the except block has ended, and it uses no `from`. CancelledError and
    KeyboardInterrupt are not Exception, so they pass.
    """
    network: str | None = None
    unexpected = ""
    too_large = False
    try:
        return await call()
    except _BodyTooLarge:
        too_large = True
    except httpx.RequestError as exc:
        network = str(exc)
    # Deliberate boundary: a typed error replaces any other failure of the HTTP library.
    except Exception as exc:
        unexpected = type(exc).__name__
    if too_large:
        raise OpenF1DataError(f"OpenF1 response body is over {MAX_BODY_BYTES} bytes")  # noqa: TRY003 - the message names the limit
    if network is not None:
        raise OpenF1NetworkError(network)
    raise OpenF1UnexpectedError(unexpected)


def _retry_wait(response: httpx.Response, attempt: int) -> float:
    """Seconds to wait before a retry. Retry-After as a plain number wins, capped. Else 1, 2, 4."""
    header = response.headers.get("Retry-After", "")
    if _RETRY_AFTER_PATTERN.fullmatch(header):
        return min(float(header), RETRY_AFTER_MAX_S)
    return 2.0**attempt


class OpenF1Client:
    """Async API client for OpenF1 API."""

    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        credentials: OpenF1Credentials | None = None,
        pacer: RequestPacer | None = None,
    ) -> None:
        self.base_url = BASE_URL
        self.sleep = sleep or asyncio.sleep
        self.pacer = pacer or RequestPacer()
        self._credentials = credentials
        # The bearer token lives here only. It never reaches a log, an error text or a repr.
        self._token: str | None = None
        # Counts the tokens obtained. A caller compares serials, so no frame keeps an old token.
        self._token_serial = 0
        self._renew_at = 0.0
        self._token_lock = asyncio.Lock()
        self.client = httpx.AsyncClient(
            transport=transport,
            # No br and no zstd: read_capped refuses them, because only one gzip or deflate layer has a growth bound.
            headers={"User-Agent": f"pitwall/{__version__}", "Accept-Encoding": "gzip, deflate"},
            timeout=10.0,
        )

    async def __aenter__(self) -> "OpenF1Client":
        await self.client.__aenter__()
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        await self.client.__aexit__(exc_type, exc_val, exc_tb)

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self.client.aclose()

    def _bearer_headers(self) -> dict[str, str] | None:
        # Built inside the HTTP call, so no frame of an escaping error holds the token.
        return {"Authorization": f"Bearer {self._token}"} if self._token else None

    async def _send_capped(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        """Send one request and read at most MAX_BODY_BYTES of the decoded answer. Raise _BodyTooLarge past it."""
        async with self.client.stream(method, url, **kwargs) as response:
            capped, too_large = await read_capped(response, MAX_BODY_BYTES, response.request)
        if too_large:
            raise _BodyTooLarge
        return capped

    async def _paced_post_token(self, credentials: OpenF1Credentials) -> httpx.Response:
        async with self.pacer.slot(self.sleep):
            return await _contained(
                lambda: self._send_capped(
                    "POST", TOKEN_URL, data={"username": credentials.username, "password": credentials.password}
                )
            )

    async def _paced_get(self, url: str) -> tuple[httpx.Response, int]:
        """Send one GET in a slot. Also return the serial of the token it carried, read inside the slot."""
        async with self.pacer.slot(self.sleep):
            serial = self._token_serial
            response = await _contained(lambda: self._send_capped("GET", url, headers=self._bearer_headers()))
        return response, serial

    async def _fetch_token(self, credentials: OpenF1Credentials) -> None:
        # Failure Modes: any answer but a 200 with a usable access_token raises OpenF1LoginError
        # with the status only. The answer body is never copied into an error.
        response = await self._paced_post_token(credentials)
        if response.status_code != 200:
            raise OpenF1LoginError(response.status_code)
        parsed = _parse_token_answer(response)
        if parsed is None:
            raise OpenF1LoginError(200)
        self._token, lifetime = parsed
        self._token_serial += 1
        self._renew_at = self.pacer.clock() + lifetime - min(TOKEN_RENEW_MARGIN_S, lifetime / 2)

    async def _ensure_token(self, stale: int | None = None) -> None:
        """Log in when there is no token, when it is due for renewal, or when `stale` was refused.

        The lock makes concurrent callers share one login. A caller that waited finds
        a newer token than `stale` and does not log in again.
        """
        credentials = self._credentials
        if credentials is None:
            return
        async with self._token_lock:
            if stale is not None and self._token_serial != stale:
                return
            if stale is None and self._token is not None and self.pacer.clock() < self._renew_at:
                return
            await self._fetch_token(credentials)

    async def _send(self, url: str) -> httpx.Response:
        """One logical request: login if due, send, and re-send once after a 401 with a new token."""
        await self._ensure_token()
        response, serial = await self._paced_get(url)
        if response.status_code == 401 and self._credentials is not None:
            await self._ensure_token(stale=serial)
            response, _ = await self._paced_get(url)
        return response

    async def _request(
        self,
        endpoint: str,
        params: dict[str, Any],
        filters: list[tuple[str, str, Any]] | None = None,
    ) -> list[Any]:
        # Loop Bound: Loop executes at most MAX_RETRIES + 1 (4) times.
        # Invariants: backoff factor doubles on each 429 response without a usable Retry-After.
        # Failure Modes: Raises OpenF1NetworkError for transport/network issues,
        # OpenF1AccessDeniedError for 401/403, OpenF1HttpError for other non-200/404/429 statuses,
        # OpenF1LoginError when the token request fails, and OpenF1RateLimitedError
        # once the retry limit is exhausted. A 200 body that is not JSON, is not UTF-8,
        # or nests past the recursion limit raises OpenF1DataError.
        query = build_query(params, filters)
        url = f"{self.base_url}/{endpoint}"
        if query:
            url = f"{url}?{query}"

        for attempt in range(MAX_RETRIES + 1):
            unreadable = False
            response = await self._send(url)
            status = response.status_code
            if status == 404:
                return []
            if status == 429:
                if attempt >= MAX_RETRIES:
                    raise OpenF1RateLimitedError()
                await self.sleep(_retry_wait(response, attempt))
                continue
            if status in (401, 403):
                raise OpenF1AccessDeniedError(status)
            if status != 200:
                raise OpenF1HttpError(status)
            try:
                return response.json()
            except (ValueError, RecursionError):
                # The raise is after the except block and has no `from`: a cause or context would keep the body.
                unreadable = True
            if unreadable:
                raise OpenF1DataError(f"Non-JSON response body from {endpoint}")  # noqa: TRY003 - the message names the endpoint
        raise OpenF1RateLimitedError()

    async def _get_stream(
        self,
        endpoint: str,
        parser: Callable[[Any], list[Any]],
        session_key: int | str,
        driver_number: int | None = None,
        date_gt: str | None = None,
        date_lt: str | None = None,
    ) -> list[Any]:
        # Invariants: session_key must be passed to identify the F1 session.
        # driver_number is optional and omitted from params if None.
        # Failure Modes: Propagates exceptions raised by _request or the parser function.
        params: dict[str, Any] = {"session_key": session_key}
        if driver_number is not None:
            params["driver_number"] = driver_number
        filters = []
        if date_gt is not None:
            filters.append(("date", ">", date_gt))
        if date_lt is not None:
            filters.append(("date", "<", date_lt))
        data = await self._request(endpoint, params, filters)
        return parser(data)

    async def get_drivers(
        self,
        session_key: int,
        date_gt: str | None = None,
        date_lt: str | None = None,
    ) -> list[SessionDriver]:
        """Fetch drivers for a session."""
        return await self._get_stream(
            "drivers",
            parse_drivers,
            session_key,
            date_gt=date_gt,
            date_lt=date_lt,
        )

    async def get_stints(
        self,
        session_key: int,
        date_gt: str | None = None,
        date_lt: str | None = None,
    ) -> list[Stint]:
        """Fetch stints for a session."""
        return await self._get_stream(
            "stints",
            parse_stints,
            session_key,
            date_gt=date_gt,
            date_lt=date_lt,
        )

    async def get_laps(
        self,
        session_key: int,
        date_gt: str | None = None,
        date_lt: str | None = None,
    ) -> list[Lap]:
        """Fetch laps for a session."""
        return await self._get_stream(
            "laps",
            parse_laps,
            session_key,
            date_gt=date_gt,
            date_lt=date_lt,
        )

    async def get_position(
        self,
        session_key: int,
        date_gt: str | None = None,
        date_lt: str | None = None,
    ) -> list[PositionUpdate]:
        """Fetch position updates for a session."""
        return await self._get_stream(
            "position",
            parse_position,
            session_key,
            date_gt=date_gt,
            date_lt=date_lt,
        )

    async def get_intervals(
        self,
        session_key: int,
        date_gt: str | None = None,
        date_lt: str | None = None,
    ) -> list[IntervalPoint]:
        """Fetch interval points for a session."""
        return await self._get_stream(
            "intervals",
            parse_intervals,
            session_key,
            date_gt=date_gt,
            date_lt=date_lt,
        )

    async def get_pit(
        self,
        session_key: int,
        date_gt: str | None = None,
        date_lt: str | None = None,
    ) -> list[PitStop]:
        """Fetch pit stops for a session."""
        return await self._get_stream(
            "pit",
            parse_pit,
            session_key,
            date_gt=date_gt,
            date_lt=date_lt,
        )

    async def get_race_control(
        self,
        session_key: int,
        date_gt: str | None = None,
        date_lt: str | None = None,
    ) -> list[RaceControlMessage]:
        """Fetch race control messages for a session."""
        return await self._get_stream(
            "race_control",
            parse_race_control,
            session_key,
            date_gt=date_gt,
            date_lt=date_lt,
        )

    async def get_sessions(self, session_key: int | str) -> list[Session]:
        """Fetch sessions matching the session key."""
        return await self._get_stream("sessions", parse_sessions, session_key)

    async def get_location(
        self,
        session_key: int,
        driver_number: int | None = None,
        date_gt: str | None = None,
        date_lt: str | None = None,
    ) -> list[LocationPoint]:
        """Fetch driver location data for a session."""
        return await self._get_stream(
            "location",
            parse_location,
            session_key,
            driver_number=driver_number,
            date_gt=date_gt,
            date_lt=date_lt,
        )
