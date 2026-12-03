"""The probe ledger and the recording transport (moved out of live_probe.py to keep each file small).

The ledger is an append-only JSON-lines file of every OpenF1 request, status
sample, watch poll and probe event. The recording transport sits between the
app and OpenF1 and writes one ledger record per request. scripts/live_probe.py
re-exports every public name, so callers keep importing them from live_probe.
"""

import json
import math
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote_plus

import httpx
from live_probe_checks import DENIED_STATUSES, SESSIONS_PATH, Record, is_token_path

from pitwall.http_cap import read_capped
from pitwall.openf1.client import MAX_BODY_BYTES

DETAIL_LIMIT = 300
MAX_RECORDS = 100_000
SESSION_TEXT_LIMIT = 100
SECRET_NAME_PARTS = ("token", "key", "secret", "password", "auth", "signature")
# OpenF1 identifiers that contain the word key but are not credentials.
PUBLIC_KEY_NAMES = frozenset({"session_key", "meeting_key"})
SESSION_META_KEYS = (
    "session_key",
    "meeting_key",
    "session_name",
    "date_start",
    "date_end",
    "circuit_short_name",
    "location",
)


_SECRET_KEYS = r"(?:access_token|refresh_token|password)"  # noqa: S105 - a regex of field names, not a credential
# Order matters: the quoted form first, so the bare form never sees a quote.
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # A token is long. A short word after "bearer" is prose, unless the text ends there (a token cut by a cap).
    (re.compile(r"\b(bearer)\s+(?:[A-Za-z0-9._~+/=-]{16,}|[A-Za-z0-9._~+/=-]+$)", re.IGNORECASE), r"\1 [REDACTED]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]*(?:\.[A-Za-z0-9_-]*)*"), "[REDACTED]"),
    (re.compile(rf"({_SECRET_KEYS}[\"']?\s*[:=]\s*)([\"'])[^\"']*[\"']?", re.IGNORECASE), r"\1\2[REDACTED]\2"),
    (re.compile(rf"({_SECRET_KEYS}[\"']?\s*[:=]\s*)[^\s\"'&,;}}]+", re.IGNORECASE), r"\1[REDACTED]"),
)


def _scrub_secrets(text: str) -> str:
    """Hide a bearer token, a JWT, and the value of a token or password field."""
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def clean_text(text: str, limit: int | None = None) -> str:
    """Hide secrets, replace every non-printable character with a space, then cap the length.

    The scrub runs before the cap, so a token cut short by the cap is still hidden.
    """
    cleaned = "".join(char if char.isprintable() else " " for char in _scrub_secrets(text))
    return cleaned if limit is None else cleaned[:limit]


class Ledger:
    """Append-only JSON-lines record of a probe run.

    Each record is written and closed on its own, so a killed probe still
    leaves its evidence on disk. Bound: at most `limit` records plus one final
    `ledger_full` event. After that `full` is True and `add` drops every record,
    so a stuck run cannot fill the disk or the memory.
    """

    def __init__(self, path: Path, limit: int = MAX_RECORDS) -> None:
        self.path = path
        self.limit = limit
        self.full = False
        self.records: list[Record] = []

    def _write(self, record: Record) -> None:
        self.records.append(record)
        with self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")

    def add(self, record: Record) -> None:
        if self.full:
            return
        self._write(record)
        if len(self.records) >= self.limit:
            self.full = True
            stamp = record.get("ts") or datetime.now(UTC).isoformat()
            self._write({"kind": "event", "ts": stamp, "name": "ledger_full", "run": 0, "limit": self.limit})


def _parse_line(path: Path, number: int, line: bytes) -> Record:
    """Parse one ledger line; a line that is not a UTF-8 JSON object is an error with its line number."""
    try:
        record = json.loads(line.decode("utf-8"))
    # A deep line ends in RecursionError. Its cause is not a ValueError, so read_ledger does not skip it as a cut write.
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"{path}:{number}: not valid JSON") from exc  # noqa: TRY003 - names the bad line
    if not isinstance(record, dict):
        raise ValueError(f"{path}:{number}: not a JSON object")  # noqa: TRY003, TRY004 - names the bad line; the contract is ValueError
    return record


def read_ledger(path: Path) -> list[Record]:
    """Load a saved ledger.

    A last line that is not valid UTF-8 or not JSON is a write cut short by a
    kill. It is skipped with one warning. A bad line anywhere else is an error
    with its line number. Lines split on the newline byte only: a status text
    may hold U+2028 or U+0085, which json.dumps writes raw.
    """
    lines = path.read_bytes().split(b"\n")
    if lines[-1] == b"":
        lines.pop()
    records: list[Record] = []
    for number, line in enumerate(lines, start=1):
        try:
            records.append(_parse_line(path, number, line))
        except ValueError as exc:
            cut_write = number == len(lines) and isinstance(exc.__cause__, ValueError)
            if not cut_write:
                raise
            print(
                f"live_probe: ignoring the last line of {path}: it is not valid JSON (a write was cut short)",
                file=sys.stderr,
            )
    return records


@dataclass(frozen=True)
class Outage:
    """A window in which the probe fails every OpenF1 request, for the failure drill."""

    start: datetime
    end: datetime

    def covers(self, moment: datetime) -> bool:
        return self.start <= moment < self.end


def _redact_query(query: str) -> str:
    """Replace the value of every query parameter whose name looks like a credential."""
    parts: list[str] = []
    for part in query.split("&"):
        name, separator, _value = part.partition("=")
        lowered = unquote_plus(name).lower()
        secret = any(word in lowered for word in SECRET_NAME_PARTS) and lowered not in PUBLIC_KEY_NAMES
        parts.append(f"{name}=[REDACTED]" if separator and secret else part)
    return "&".join(parts)


def _is_plain_number(value: object) -> bool:
    """True for null, a bool, an int, or a finite float: the values a ledger line may carry from OpenF1."""
    if isinstance(value, float):
        return math.isfinite(value)
    return value is None or isinstance(value, bool | int)


def _session_meta(session: Record) -> Record:
    """Copy the session fields the report needs; only scalar values survive, text is cleaned and capped."""
    meta: Record = {}
    for key in SESSION_META_KEYS:
        value = session.get(key)
        if isinstance(value, str):
            value = clean_text(value, SESSION_TEXT_LIMIT)
        elif not _is_plain_number(value):
            value = None
        meta[key] = value
    return meta


def _request_record(request: httpx.Request, phase: str, sent_at: datetime) -> Record:
    return {
        "kind": "http",
        "phase": phase,
        "ts": sent_at.isoformat(),
        "method": request.method,
        "path": request.url.path,
        "query": _redact_query(request.url.query.decode("ascii", errors="replace")),
        "status": None,
        "elapsed_ms": None,
        "bytes": None,
        "records": None,
        "error": None,
        "detail": None,
        "injected": False,
    }


def _describe_body(path: str, status: int, body: bytes) -> Record:
    """Summarize a response body for the ledger without keeping the body.

    A token response is never inspected: it carries a credential.
    """
    if is_token_path(path):
        return {}
    if status != 200:
        return {"detail": clean_text(body[:DETAIL_LIMIT].decode("utf-8", errors="replace"), DETAIL_LIMIT)}
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):
        return {"detail": "the response body is not JSON"}
    if not isinstance(payload, list):
        return {}
    described: Record = {"records": len(payload)}
    if path == SESSIONS_PATH and payload and isinstance(payload[-1], dict):
        described["session"] = _session_meta(payload[-1])
    return described


def _elapsed_ms(timer: float) -> float:
    return round((time.monotonic() - timer) * 1000, 1)


class RecordingTransport(httpx.AsyncBaseTransport):
    """Wrap the real transport and append one ledger record per OpenF1 request.

    It records the request line, the status, the timing, and the size. It never
    records a header (the Authorization header carries a credential) and never
    inspects a token response.
    """

    def __init__(
        self,
        inner: httpx.AsyncBaseTransport,
        ledger: Ledger,
        clock: Callable[[], datetime],
        outage: Outage | None = None,
    ) -> None:
        self.inner = inner
        self.ledger = ledger
        self.clock = clock
        self.outage = outage
        self.phase = "watch"
        self.denied_since: datetime | None = None

    def _track_denial(self, status: int, sent_at: datetime) -> None:
        if status in DENIED_STATUSES:
            self.denied_since = self.denied_since or sent_at
        else:
            self.denied_since = None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        sent_at = self.clock()
        record = _request_record(request, self.phase, sent_at)
        if self.outage is not None and self.outage.covers(sent_at):
            self.ledger.add({**record, "error": "ConnectError", "injected": True})
            raise httpx.ConnectError("live probe injected outage", request=request)  # noqa: TRY003 - names the drill
        timer = time.monotonic()
        try:
            response = await self.inner.handle_async_request(request)
            response, over_limit = await read_capped(response, MAX_BODY_BYTES, request)
            body = response.content
        except httpx.HTTPError as exc:
            # Failure mode: the request produced no response. Record why, then
            # let the app's client see the same error it sees without the probe.
            self.ledger.add({**record, "error": type(exc).__name__, "elapsed_ms": _elapsed_ms(timer)})
            raise
        # A token answer says nothing about access to the data: a 200 from the
        # token endpoint before each refused call must not reset the clock.
        if not is_token_path(request.url.path):
            self._track_denial(response.status_code, sent_at)
        # Over the limit: the ledger says why, and the app client raises its own error from the same capped body.
        if over_limit:
            described: Record = {"detail": f"the response body is over {MAX_BODY_BYTES} bytes"}
        else:
            described = _describe_body(request.url.path, response.status_code, body)
        self.ledger.add(
            {
                **record,
                "status": response.status_code,
                "elapsed_ms": _elapsed_ms(timer),
                "bytes": len(body),
                **described,
            }
        )
        return response

    async def aclose(self) -> None:
        """Do nothing: the app closes its client after every run and the probe reuses the inner transport."""
