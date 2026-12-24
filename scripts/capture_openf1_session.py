#!/usr/bin/env python3
"""OpenF1 Session Capture Script.

Downloads stream endpoints and multi-driver location chunks of one finished session.
The script uses only the standard library, so plain python3 runs it.

Exit codes:
  0  complete capture
  2  usage error
  3  incomplete capture: the manifest lists every gap and the captured files stay on disk
  4  a file or its folder cannot be written: the capture stops, and the old file stays

--drivers works only with --plan-only, because a capture takes the drivers from the session. --date-start and
--date-end work only together. With neither of them, the script takes both times from the session. A capture with
--drivers, with one time, with an empty time or with two times that the script cannot use is a usage error. The script
then sends no request and writes no file. A bad time in the answer of OpenF1 is a gap in the manifest (exit code 3).

The manifest holds the circuit name of the session as circuit_short_name. The name comes with the session times,
so it is null when the command line gives both times: then the script does not ask for the session.

The script sends at most one request every 2.1 seconds. That stays below the OpenF1 limit of
30 requests per minute and 3 per second for clients without a subscription.
"""

import argparse
import contextlib
import datetime
import errno
import http.client
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_INCOMPLETE = 3
EXIT_WRITE = 4

# Each user can read a captured file, also when the old file was private: the data is public.
# mkstemp makes a file that only its owner can read.
FILE_MODE = 0o644

MAX_DRIVERS_CAP = 40
MAX_WINDOWS_CAP = 200
STREAMS = ("drivers", "laps", "position", "intervals", "stints", "pit", "race_control")

# Spacing of 2.1 s allows at most 29 requests in any closed 60 s window.
MIN_INTERVAL_S = 2.1
# Total attempts per URL: the first try plus three retries. Only 429 and transport errors retry.
MAX_ATTEMPTS = 4
RETRY_AFTER_CAP_S = 60.0
BACKOFF_BASE_S = 5.0
REQUEST_TIMEOUT_S = 60.0
RETRYABLE_STATUSES = (0, 429)  # status 0 marks a transport error
# One answer has at most this many bytes. The script uses only the standard library, so it cannot import the app limit.
# The largest real answer has 3216688 bytes (a whole-session intervals answer).
MAX_BODY_BYTES = 16_000_000
# One answer has at most this many levels of lists and objects. The list of rows is level 1. A real answer has 3.
# The check keeps json.dump, which recurses for each level, far below the recursion limit of the interpreter.
MAX_JSON_DEPTH = 50
# Status of an answer over MAX_BODY_BYTES. It is not in RETRYABLE_STATUSES, so the script asks once.
STATUS_TOO_LARGE = -1

Fetch = Callable[[str, float], tuple[int, Mapping[str, str], str]]
Sleep = Callable[[float], None]
Clock = Callable[[], float]
Gap = dict[str, object]


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Capture OpenF1 session data.",
        epilog=(
            "Exit codes:\n"
            "  0  complete capture\n"
            "  2  usage error\n"
            "  3  incomplete capture (the manifest lists each gap)\n"
            "  4  a file or its folder cannot be written (the old file stays)"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("meeting_key", type=int, help="Meeting key")
    parser.add_argument("session_key", type=int, help="Session key")
    parser.add_argument("--plan-only", action="store_true", help="Print plan URLs and exit")
    parser.add_argument(
        "--date-start",
        type=str,
        default=None,
        help="Start time, in UTC when it has no offset. Give it with --date-end",
    )
    parser.add_argument(
        "--date-end",
        type=str,
        default=None,
        help=(
            "End time, in UTC when it has no offset. Give it with --date-start. "
            "Give an offset on both times or on neither. With both times, the recording has no circuit name"
        ),
    )
    parser.add_argument(
        "--drivers", type=str, default=None, help="Comma-separated driver numbers. Only with --plan-only"
    )
    return parser.parse_args(argv)


def location_windows(start_dt: datetime.datetime, end_dt: datetime.datetime) -> Iterator[tuple[str, str]]:
    """Yield 10-minute (start, end) windows. The loop runs at most MAX_WINDOWS_CAP times."""
    current_dt = start_dt
    for _ in range(MAX_WINDOWS_CAP):
        if current_dt >= end_dt:
            return
        next_dt = min(current_dt + datetime.timedelta(minutes=10), end_dt)
        yield current_dt.strftime("%Y-%m-%dT%H:%M:%S"), next_dt.strftime("%Y-%m-%dT%H:%M:%S")
        current_dt = next_dt


def location_url(session_key: int, drv: int, start_s: str, end_s: str) -> str:
    """Build the URL of one location window."""
    return (
        f"https://api.openf1.org/v1/location?session_key={session_key}"
        f"&driver_number={drv}&date%3E{start_s}&date%3C{end_s}"
    )


def parse_bound(value: object) -> datetime.datetime:
    """Parse an ISO time that may end in Z. A time with an offset comes back in UTC.

    A value that is not text and a time that has no UTC date raise ValueError.
    """
    if not isinstance(value, str):
        raise ValueError("a time must be text")  # noqa: TRY003, TRY004 - the callers catch ValueError for each unusable time
    moment = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        return moment
    try:
        # A request holds no offset, and the times of OpenF1 are in UTC.
        return moment.astimezone(datetime.UTC)
    except OverflowError:
        raise ValueError("a time must be in the years 1 to 9999 in UTC") from None  # noqa: TRY003 - the message goes to the user as the usage error


def given_bounds(date_start: str, date_end: str) -> tuple[datetime.datetime, datetime.datetime]:
    """Return the two times of the command line. Raise ValueError for a pair that the script cannot use."""
    start_dt, end_dt = parse_bound(date_start), parse_bound(date_end)
    if not usable_bounds(start_dt, end_dt):
        raise ValueError(  # noqa: TRY003 - the message goes to the user as the usage error
            "--date-start and --date-end must be times with an offset on both or on neither, "
            "and the end must come after the start"
        )
    return start_dt, end_dt


def plan_lines(session_key: int, date_start: str, date_end: str, drivers_str: str) -> tuple[list[str], bool]:
    """Return the planned URLs and whether the plan was cut at MAX_WINDOWS_CAP windows. Raise ValueError for a bad value."""
    start_dt, end_dt = given_bounds(date_start, date_end)
    try:
        drivers = [int(d.strip()) for d in drivers_str.split(",") if d.strip()]
    except ValueError:
        drivers = None
    if drivers is None:
        raise ValueError("--drivers must be a comma-separated list of whole numbers")  # noqa: TRY003 - the message goes to the user as the usage error
    lines = [f"https://api.openf1.org/v1/{stream}?session_key={session_key}" for stream in STREAMS]
    for drv in drivers:
        lines.extend(location_url(session_key, drv, a, b) for a, b in location_windows(start_dt, end_dt))
    cut = end_dt - start_dt > datetime.timedelta(minutes=10 * MAX_WINDOWS_CAP)
    return lines, cut and bool(drivers)


def print_plan(session_key: int, date_start: str, date_end: str, drivers_str: str) -> None:
    """Print the planned URLs for plan-only mode. Nothing prints when a value is bad, and ValueError names it."""
    lines, cut = plan_lines(session_key, date_start, date_end, drivers_str)
    print("\n".join(lines))
    if cut:
        sys.stderr.write(f"Plan cut at {MAX_WINDOWS_CAP} windows for each driver.\n")


class NoRedirects(urllib.request.HTTPRedirectHandler):
    """Follow no redirect. Each redirect is the answer, and urllib raises an HTTPError of its code without a read of the body."""

    def http_error_302(self, req, fp, code, msg, headers):
        try:
            return super().http_error_302(req, fp, code, msg, headers)
        except ValueError:
            # Failure mode: urllib cannot parse the target. Its error does not hold the answer, so only this line can close it.
            fp.close()
            raise

    # urllib calls the method of the code, and the base class binds each name to its own function.
    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = urllib.request.build_opener(NoRedirects)


def real_fetch(url: str, timeout: float) -> tuple[int, Mapping[str, str], str]:
    """Run one HTTP GET. Returns (status, headers, body). Status 0 means a transport error."""
    if not url.startswith("https://"):
        raise ValueError("refusing non-https URL")  # noqa: TRY003 - one-off guard, no custom exception needed
    req = urllib.request.Request(url, headers={"User-Agent": "pitwall-capture/1.0"})  # noqa: S310 - https enforced above
    try:
        with OPENER.open(req, timeout=timeout) as resp:
            # Bound: one read of at most MAX_BODY_BYTES + 1 bytes. The extra byte shows that the answer is too large.
            raw = resp.read(MAX_BODY_BYTES + 1)
            if len(raw) > MAX_BODY_BYTES:
                return STATUS_TOO_LARGE, {}, ""
            return resp.status, dict(resp.headers.items()), raw.decode("utf-8")
    except urllib.error.HTTPError as exc:
        # No caller reads the body of an error answer, so it stays unread: one less read that can fail.
        with exc:
            return exc.code, dict(exc.headers.items()), ""
    except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as exc:
        # Failure mode: no usable answer (no connection, a body cut short, bytes that are not UTF-8, or a redirect target that cannot be parsed).
        return 0, {}, str(exc)


def retry_wait(status: int, headers: Mapping[str, str], attempt: int) -> float:
    """Return the seconds to wait before a retry. The result never exceeds RETRY_AFTER_CAP_S."""
    raw = {key.lower(): value for key, value in headers.items()}.get("retry-after")
    if status == 429 and raw is not None:
        try:
            seconds = float(raw)
        except ValueError:
            seconds = -1.0
        if seconds >= 0.0:  # a NaN or negative value falls through to the backoff
            return min(seconds, RETRY_AFTER_CAP_S)
    return min(BACKOFF_BASE_S * 2**attempt, RETRY_AFTER_CAP_S)


class RateLimitedClient:
    """GET client that spaces requests and retries 429 answers a bounded number of times."""

    def __init__(self, fetch: Fetch, sleep: Sleep, clock: Clock) -> None:
        self._fetch = fetch
        self._sleep = sleep
        self._clock = clock
        self._last_sent: float | None = None

    def _pace(self) -> None:
        if self._last_sent is not None:
            wait = MIN_INTERVAL_S - (self._clock() - self._last_sent)
            if wait > 0:
                self._sleep(wait)
        self._last_sent = self._clock()

    def get(self, url: str) -> tuple[int, str]:
        """Return (status, body). Make at most MAX_ATTEMPTS requests for one URL."""
        status, body = 0, ""
        for attempt in range(MAX_ATTEMPTS):
            self._pace()
            status, headers, body = self._fetch(url, REQUEST_TIMEOUT_S)
            if status not in RETRYABLE_STATUSES:
                return status, body
            if attempt < MAX_ATTEMPTS - 1:
                self._sleep(retry_wait(status, headers, attempt))
        sys.stderr.write(f"giving up after {MAX_ATTEMPTS} attempts: {url}\n")
        return status, body


def is_nested_too_deep(data: object) -> bool:
    """Return True when data has more than MAX_JSON_DEPTH levels of lists and objects. The walk uses no recursion."""
    level = [data]
    # Bound: MAX_JSON_DEPTH turns. Each turn replaces the nodes of one level with the lists and objects below them.
    for _ in range(MAX_JSON_DEPTH):
        level = [child for node in level for child in children_of(node) if isinstance(child, list | dict)]
    return bool(level)


def children_of(node: object) -> list[object]:
    """Return the values of an object, the items of a list, and nothing for any other value."""
    if isinstance(node, dict):
        return list(node.values())
    return list(node) if isinstance(node, list) else []


def fetch_rows(client: RateLimitedClient, url: str) -> tuple[list[dict] | None, str | None]:
    """Return (rows, None) on success or (None, cause) on failure. HTTP 404 means no rows."""
    status, body = client.get(url)
    if status == 404:
        return [], None
    if status == 0:
        return None, "transport error"
    if status == STATUS_TOO_LARGE:
        return None, "body too large"
    if status != 200:
        return None, f"HTTP {status}"
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return None, "non-JSON body"
    if not isinstance(data, list):
        return None, "JSON is not a list"
    if not all(isinstance(row, dict) for row in data):
        return None, "JSON is not a list of objects"
    if is_nested_too_deep(data):
        return None, "JSON is nested too deep"
    return data, None


class WriteError(Exception):
    """A file or its folder cannot be written. The text names the path and the cause."""


@contextlib.contextmanager
def writing_to(path: Path) -> Iterator[None]:
    """Turn an OSError of the block into a WriteError for the path."""
    try:
        yield
    except OSError as exc:
        raise WriteError(f"cannot write {path}: {exc.strerror}") from exc  # noqa: TRY003 - the message goes to the user


def fill_json_file(descriptor: int, data: object) -> None:
    """Fill the open file with data as indented JSON. The file is closed at the end, also after an error."""
    handle = os.fdopen(descriptor, "w", encoding="utf-8")
    try:
        json.dump(data, handle, indent=2)
        os.fchmod(descriptor, FILE_MODE)
    except BaseException:
        # The close writes the rest of the text, so it can fail too. The caller gets the first error.
        with contextlib.suppress(OSError):
            handle.close()
        raise
    handle.close()


def write_json(path: Path, data: object) -> None:
    """Put data at the path as indented JSON in one step: write a scratch file, then rename it. A failure keeps the old file.

    replace_file in src/pitwall/jobfile.py writes in the same way, but it does not look at the write bit of the old file.
    This script cannot import it, because plain python3 has no pitwall. After an exception, also a KeyboardInterrupt, the
    function removes the scratch file. The scratch file can stay after a signal that ends the process (a kill or a closed
    terminal), after a KeyboardInterrupt in mkstemp or in the cleanup, or when the removal fails.
    """
    with writing_to(path):
        # A rename does not look at the mode of the old file. Git ignores these files, so a write-protected one must stay.
        if path.exists() and not os.access(path, os.W_OK):
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES))
        descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=f"{path.stem}.", suffix=".scratch")
        scratch = Path(name)
        try:
            fill_json_file(descriptor, data)
            scratch.replace(path)
        except BaseException:
            # The caller gets the first error, not a second one of the cleanup.
            with contextlib.suppress(OSError):
                scratch.unlink()
            raise


def capture_streams(client: RateLimitedClient, session_key: int, fixtures_dir: Path, gaps: list[Gap]) -> list[dict]:
    """Fetch the primary streams. Return the drivers rows and append a gap for each failure."""
    drivers_data: list[dict] = []
    for stream in STREAMS:
        rows, cause = fetch_rows(client, f"https://api.openf1.org/v1/{stream}?session_key={session_key}")
        if rows is None:
            sys.stderr.write(f"capture FAILED for {stream}: {cause} — no fixture written\n")
            gaps.append({"kind": "stream", "name": stream, "cause": cause})
            continue
        write_json(fixtures_dir / f"{stream}.json", rows)
        if stream == "drivers":
            drivers_data = rows
    return drivers_data


def usable_bounds(start: datetime.datetime, end: datetime.datetime) -> bool:
    """True when the times mix no naive and aware value, end after start, and end plus one window fits the calendar."""
    if (start.tzinfo is None) != (end.tzinfo is None):
        return False
    try:
        end + datetime.timedelta(minutes=10)
    except OverflowError:
        return False
    return end > start


def fetch_session(client: RateLimitedClient, session_key: int) -> tuple[dict, str]:
    """Return the row of the session, or an empty row, and the cause to record when the row gives no times."""
    rows, cause = fetch_rows(client, f"https://api.openf1.org/v1/sessions?session_key={session_key}")
    return rows[0] if rows else {}, cause or "session not found"


def resolve_bounds(
    date_start: object, date_end: object, cause: str, gaps: list[Gap]
) -> tuple[datetime.datetime, datetime.datetime] | None:
    """Return the session time bounds, or None after recording a gap. The gap holds `cause` when a time is missing."""
    if date_start and date_end:
        cause = "invalid start or end time"
        try:
            bounds = parse_bound(date_start), parse_bound(date_end)
        except ValueError:
            bounds = None
        if bounds is not None and usable_bounds(*bounds):
            return bounds
    sys.stderr.write(f"Error: could not resolve session start and end times ({cause}).\n")
    gaps.append({"kind": "session_times", "cause": cause})
    return None


def fetch_locations(
    client: RateLimitedClient,
    session_key: int,
    drv: int,
    bounds: tuple[datetime.datetime, datetime.datetime],
    gaps: list[Gap],
) -> list[dict]:
    """Fetch a driver's locations in 10-minute windows and append a gap for each failed window."""
    points: list[dict] = []
    for start_s, end_s in location_windows(*bounds):
        rows, cause = fetch_rows(client, location_url(session_key, drv, start_s, end_s))
        if rows is None:
            sys.stderr.write(f"location window FAILED: {cause} — window skipped\n")
            gaps.append(
                {"kind": "location_window", "driver_number": drv, "start": start_s, "end": end_s, "cause": cause}
            )
            continue
        points.extend(rows)
    start, end = bounds
    # location_windows stops at MAX_WINDOWS_CAP windows. A longer span is cut, and the manifest says where.
    cap_span = datetime.timedelta(minutes=10 * MAX_WINDOWS_CAP)
    if end - start > cap_span:
        gaps.append(
            {
                "kind": "location_window",
                "driver_number": drv,
                "start": (start + cap_span).strftime("%Y-%m-%dT%H:%M:%S"),
                "end": end.strftime("%Y-%m-%dT%H:%M:%S"),
                "cause": "window cap reached",
            }
        )
    return points


def driver_numbers(rows: list[dict]) -> list[int]:
    """Return the sorted driver numbers of the rows. A row without a whole number is skipped."""
    # The filter runs before the set is built: a list or an object is not hashable and would raise TypeError.
    candidates = (row.get("driver_number") for row in rows)
    numbers = {n for n in candidates if isinstance(n, int) and not isinstance(n, bool)}
    return sorted(numbers)[:MAX_DRIVERS_CAP]


def location_order(point: dict) -> tuple[str, int]:
    """Sort key for location rows. A missing or wrong-typed field sorts first and never raises."""
    date, number = point.get("date"), point.get("driver_number")
    return (date if isinstance(date, str) else "", number if isinstance(number, int) else 0)


def default_fixtures_root() -> Path:
    """Return data/fixtures under the repository root."""
    return Path(os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "fixtures")))


def capture_session(
    client: RateLimitedClient,
    meeting_key: int,
    session_key: int,
    date_start: str | None,
    date_end: str | None,
    fixtures_dir: Path,
) -> list[Gap]:
    """Capture the session into the folder and return the gaps. The first failed write raises WriteError."""
    with writing_to(fixtures_dir):
        fixtures_dir.mkdir(parents=True, exist_ok=True)
    gaps: list[Gap] = []

    drv_nums = driver_numbers(capture_streams(client, session_key, fixtures_dir, gaps))
    if not drv_nums and not any(gap.get("name") == "drivers" for gap in gaps):
        # Guard: a wrong session key answers 404 for each stream. Without this gap,
        # a capture with no data would pass as complete.
        sys.stderr.write("capture FAILED for drivers: no drivers — wrong session key, or no data yet\n")
        gaps.append({"kind": "stream", "name": "drivers", "cause": "no drivers"})

    locations: list[dict] = []
    session: dict = {}
    cause = "no start or end time"
    if date_start is None and date_end is None:
        session, cause = fetch_session(client, session_key)
        date_start, date_end = session.get("date_start"), session.get("date_end")
    circuit_name = session.get("circuit_short_name")
    bounds = resolve_bounds(date_start, date_end, cause, gaps)
    if bounds is not None:
        for drv in drv_nums:
            locations.extend(fetch_locations(client, session_key, drv, bounds, gaps))
        locations.sort(key=location_order)
        # An all-failed run writes no location.json, so the gaps cannot pass for an empty session.
        if locations or not gaps:
            write_json(fixtures_dir / "location.json", locations)

    manifest = {
        "meeting_key": meeting_key,
        "session_key": session_key,
        # The replay shows this name in the caption of the track map. No name is no gap: the caption shows the time only.
        "circuit_short_name": circuit_name if isinstance(circuit_name, str) else None,
        "captured_at": datetime.datetime.now(datetime.UTC).isoformat(),
        "driver_count": len(drv_nums),
        "location_records": len(locations),
        "complete": not gaps,
        "gaps": gaps,
    }
    write_json(fixtures_dir / "manifest.json", manifest)
    return gaps


def run_network_capture(
    meeting_key: int,
    session_key: int,
    date_start: str | None,
    date_end: str | None,
    *,
    fetch: Fetch = real_fetch,
    sleep: Sleep = time.sleep,
    clock: Clock = time.monotonic,
    fixtures_root: Path | None = None,
) -> int:
    """Run the capture and return the exit code. Captured files stay on disk after a gap or a failed write."""
    fixtures_dir = (fixtures_root or default_fixtures_root()) / f"{meeting_key}_{session_key}"
    client = RateLimitedClient(fetch, sleep, clock)
    try:
        gaps = capture_session(client, meeting_key, session_key, date_start, date_end, fixtures_dir)
    except WriteError as exc:
        sys.stderr.write(f"Capture STOPPED: {exc}\n")
        return EXIT_WRITE
    if gaps:
        sys.stderr.write(f"Capture INCOMPLETE: {len(gaps)} gap(s) listed in {fixtures_dir / 'manifest.json'}\n")
        return EXIT_INCOMPLETE
    print(fixtures_dir / "manifest.json")
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    """Run the script and return the exit code."""
    args = parse_args(argv)

    if args.plan_only:
        if not args.date_start or not args.date_end or not args.drivers:
            sys.stderr.write("Usage error: --plan-only needs --date-start, --date-end and --drivers.\n")
            return EXIT_USAGE
        try:
            print_plan(args.session_key, args.date_start, args.date_end, args.drivers)
        except ValueError as exc:
            sys.stderr.write(f"Usage error: {exc}\n")
            return EXIT_USAGE
        return EXIT_OK

    if args.drivers is not None:
        sys.stderr.write(
            "Usage error: --drivers works only with --plan-only. A capture takes the drivers from the session.\n"
        )
        return EXIT_USAGE
    times = (args.date_start, args.date_end)
    if times != (None, None) and not all(times):
        sys.stderr.write(
            "Usage error: give both --date-start and --date-end, or give neither. An empty value does not count.\n"
        )
        return EXIT_USAGE
    if all(times):
        try:
            # This check comes before the first write, so a wrong pair of times cannot replace an earlier capture.
            # It drops the result, because the capture reads the two texts itself.
            given_bounds(*times)
        except ValueError as exc:
            sys.stderr.write(f"Usage error: {exc}\n")
            return EXIT_USAGE
    return run_network_capture(args.meeting_key, args.session_key, args.date_start, args.date_end)


if __name__ == "__main__":
    sys.exit(main())
