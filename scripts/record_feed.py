#!/usr/bin/env python3
"""Record the free F1 live-timing feed (SignalR Core, server-sent events) until a set time.

Usage: python -I record_feed.py OUT_DIR END_UTC [--remove-job LABEL] [--dry-run]
  END_UTC: the stop time, like 2026-12-05T15:30:00 (UTC). It has no offset, or a zero offset (Z or +00:00).

--dry-run prints the plan to stdout and exits 0. It sends no request, makes no folder or file and runs no program.

Writes OUT_DIR/raw-<n>.txt (one record of connection n on each line), OUT_DIR/log.txt (one event on each line)
and OUT_DIR/summary.json.

raw-N.txt holds each record as the feed sent it, control characters included. A reader must not print the file to a
terminal as it is. log.txt holds no stream address and no connection token. It gets one line with the type of the error
for each ping that fails. The server drops a client that is quiet for 30 s, so such a line can be the cause of a new
connection.

Exit codes: 0 when the run wrote at least one record, 1 when it wrote none, 2 for a bad command line, and 3 when
the run stopped on an error or the job removal failed (stderr then holds the traceback or the failed step, and
OUT_DIR/summary.json still holds the counts). With --remove-job the job removal runs on each exit path, also after a
KeyboardInterrupt.

Bounds: the recording stops at END_UTC, also when no line comes. It makes at most MAX_CONNECTS connections.
After a dropped connection it waits 5, 10, 20, 40, then 60 s (and never past END_UTC).

The script imports pitwall.f1feed, so run it with the project interpreter (`uv run python scripts/record_feed.py`).
"""

import argparse
import asyncio
import contextlib
import json
import os
import re
import shlex
import subprocess
import sys
import traceback
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TextIO

import httpx

from pitwall import jobloop
from pitwall.f1feed import FeedError
from pitwall.f1feed.errors import NO_CONNECTION_ID, FeedProtocolError, FeedTooLargeError
from pitwall.f1feed.limits import MAX_ANSWER_BYTES
from pitwall.f1feed.records import parse_record
from pitwall.f1feed.stream import iter_data_lines
from pitwall.http_cap import read_capped

BASE = "https://livetiming.formula1.com/signalrcore"
RS = "\x1e"
TOPICS = [
    "Heartbeat",
    "ExtrapolatedClock",
    "TopThree",
    "TimingStats",
    "TimingAppData",
    "WeatherData",
    "TrackStatus",
    "DriverList",
    "RaceControlMessages",
    "SessionInfo",
    "SessionData",
    "LapCount",
    "TimingData",
    "TeamRadio",
    "PitLaneTimeCollection",
    "CarData.z",
    "Position.z",
    "ChampionshipPrediction",
]
USER_AGENT = "pitwall-feed-recorder/0.1"
MAX_CONNECTS = 40
MAX_RAW_BYTES = 268_435_456
PING_S = 10.0
READ_TIMEOUT_S = 60.0
BACKOFF_BASE_S = 5
BACKOFF_CAP_S = 60
LAUNCHCTL = "/bin/launchctl"
# Bound: the bootout waits at most this long. A longer wait counts as a failed bootout.
BOOTOUT_TIMEOUT_S = 30.0
END_NOT_ISO = "END_UTC is not an ISO 8601 time"
END_BAD_OFFSET = "END_UTC must have no offset or a zero offset (Z or +00:00)"
# A launchd label: it starts with a letter or digit, so it is never an option, and it has no slash or white space.
LABEL_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
BAD_LABEL = "the job label must match [A-Za-z0-9][A-Za-z0-9._-]{0,127}"


def _utc_now() -> datetime:
    return datetime.now(UTC)


def parse_end_utc(text: str) -> datetime:
    """Return the end time as an aware UTC time. Raise ValueError for a bad text or an offset that is not zero.

    A text with no offset is read as UTC. A non-zero offset is refused, because dropping it would move the end.
    """
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(END_NOT_ISO) from None
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    if moment.utcoffset() != timedelta(0):
        raise ValueError(END_BAD_OFFSET)
    return moment.astimezone(UTC)


def _end_argument(text: str) -> str:
    """The argparse check of END_UTC. It keeps the text, and a bad text ends the command line with exit 2."""
    try:
        parse_end_utc(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None
    return text


@dataclass(frozen=True)
class Env:
    """The seams of a run. A test gives a transport, a clock and a wait. A real run uses the defaults."""

    transport: httpx.AsyncBaseTransport | None = None
    now: Callable[[], datetime] = _utc_now
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    max_raw_bytes: int = MAX_RAW_BYTES


@dataclass
class Tally:
    """What the run wrote so far. A connection that the end time cancels keeps its count here."""

    records: int = 0
    raw_bytes: int = 0
    feed_counts: Counter[str] = field(default_factory=Counter)


def log(out_dir: Path, env: Env, text: str) -> None:
    with (out_dir / "log.txt").open("a", encoding="utf-8") as handle:
        handle.write(f"{env.now():%Y-%m-%dT%H:%M:%SZ} {text}\n")


async def ping_loop(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    end: datetime,
    env: Env,
    params: dict[str, str] | None = None,
    *,
    on_failure: Callable[[Exception], None],
) -> None:
    """Send a ping every PING_S seconds until END: the server drops a client that is quiet for 30 s.

    `on_failure` gets the error of each ping that failed. After a bad status the pings go on. Any other error ends
    them.
    """
    while env.now() < end:
        await env.sleep(PING_S)
        try:
            answer = await client.post(url, params=params, content=json.dumps({"type": 6}) + RS, headers=headers)
            answer.raise_for_status()
        except httpx.HTTPStatusError as exc:
            on_failure(exc)
        except Exception as exc:
            # No code reads the result of the ping task, so an error that leaves this loop is lost.
            on_failure(exc)
            return


def _count_topic(text: str, tally: Tally) -> None:
    """Count the topic of a feed record, for any spacing of its JSON text.

    A text that holds "feed" is parsed, and it counts when the parsed record is an object with `target` equal to
    `feed`. A name outside TOPICS counts as <other>, so the counter has at most len(TOPICS) + 2 keys.
    """
    if '"feed"' not in text:
        return
    try:
        record = json.loads(text)
        if not isinstance(record, dict) or record.get("target") != "feed":
            return
        topic = record["arguments"][0]
        tally.feed_counts[topic if topic in TOPICS else "<other>"] += 1
    except (ValueError, KeyError, IndexError, TypeError, RecursionError):
        # A record that nests deeper than the interpreter allows raises RecursionError. The run must go on.
        tally.feed_counts["<unparsed>"] += 1


def _negotiate_token(answer: httpx.Response) -> str:
    """Return the connection token of a negotiate answer, read as the product client reads it.

    The answer is UTF-8, whatever charset it names. httpx would read `answer.text` with the charset of the answer, and
    some of the names that Python knows raise an AssertionError or a TypeError there.
    Raise UnicodeDecodeError for an answer that is not UTF-8, and FeedProtocolError for an answer that is not a JSON
    object (also one that nests too deep) or that has no non-empty text token.
    """
    token = parse_record(answer.content.decode("utf-8")).get("connectionToken")
    if not isinstance(token, str) or not token:
        raise FeedProtocolError(NO_CONNECTION_ID)
    return token


async def _negotiate(client: httpx.AsyncClient) -> str:
    """Send the negotiate request and return the token. The answer is read with a size cap, as the product client does.

    Bound: `read_capped` keeps at most MAX_ANSWER_BYTES plus one decoded chunk. So a token holds at most 16,384
    UTF-8 bytes, its percent code takes at most 3 characters for each byte, and the stream address stays below the
    httpx limit of 65,536 characters. The status check comes before the read of the token.
    Raise httpx.DecodingError for a content encoding that `read_capped` refuses, FeedTooLargeError for a body past
    the cap, and httpx.HTTPStatusError for a bad status.
    """
    request = client.build_request("POST", f"{BASE}/negotiate", params={"negotiateVersion": "1"})
    response = await client.send(request, stream=True)
    answer, over = await read_capped(response, MAX_ANSWER_BYTES, request)
    answer.raise_for_status()
    if over:
        raise FeedTooLargeError
    return _negotiate_token(answer)


async def _read_stream(resp: httpx.Response, raw: TextIO, tally: Tally, env: Env) -> None:
    """Write each record of the stream to the raw file.

    Bound: the stream ends, the end time cancels the read, or the raw files of the run pass `env.max_raw_bytes`.
    The record that passes the cap stays in the file, and the read stops there.
    """
    chunks = resp.aiter_bytes()
    async with contextlib.aclosing(iter_data_lines(chunks)) as lines:
        async for texts in lines:
            for text in texts:
                raw.write(text + "\n")
                tally.records += 1
                tally.raw_bytes += len(text.encode("utf-8")) + 1
                _count_topic(text, tally)
                if tally.raw_bytes > env.max_raw_bytes:
                    return


async def one_connection(n: int, out_dir: Path, end: datetime, tally: Tally, env: Env) -> None:
    """Record one connection until it drops or END comes. The records go to `tally` as they are written."""
    headers = {"Content-Type": "text/plain;charset=UTF-8"}
    async with httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT}, timeout=20.0, transport=env.transport, trust_env=False
    ) as client:
        params = {"id": await _negotiate(client)}
        stream_timeout = httpx.Timeout(20.0, read=READ_TIMEOUT_S)
        accept = {"Accept": "text/event-stream"}
        async with client.stream("GET", BASE, params=params, headers=accept, timeout=stream_timeout) as resp:
            resp.raise_for_status()
            hello = json.dumps({"protocol": "json", "version": 1}) + RS
            await client.post(BASE, params=params, content=hello, headers=headers)
            call = {"type": 1, "invocationId": "0", "target": "Subscribe", "arguments": [TOPICS]}
            await client.post(BASE, params=params, content=json.dumps(call) + RS, headers=headers)
            log(out_dir, env, f"connect {n} ok")

            def log_failed_ping(exc: Exception) -> None:
                log(out_dir, env, f"connect {n} ping failed: {_failure_text(exc)}")

            pinger = asyncio.create_task(ping_loop(client, BASE, headers, end, env, params, on_failure=log_failed_ping))
            try:
                with (out_dir / f"raw-{n}.txt").open("a", encoding="utf-8", buffering=1) as raw:
                    await _read_stream(resp, raw, tally, env)
            finally:
                pinger.cancel()


def _failure_text(exc: Exception) -> str:
    """The log text of a failure: the type name and, for a bad HTTP status, the code.

    The text of an httpx error holds the stream address, and the address holds the connection token, so it stays out.
    """
    if isinstance(exc, httpx.HTTPStatusError):
        return f"{type(exc).__name__}: {exc.response.status_code}"
    return type(exc).__name__


async def _attempt(n: int, out_dir: Path, end: datetime, tally: Tally, env: Env) -> bool:
    """Run connection n. Return True when it gave a record. A failure goes to the log and gives False.

    The end time stops the read with no error: `asyncio.timeout` cancels the connection at END, also when no line
    comes, and the count of the records that were written stays in `tally`.
    """
    before = tally.records
    remaining = max((end - env.now()).total_seconds(), 0.0)
    try:
        async with asyncio.timeout(remaining):
            await one_connection(n, out_dir, end, tally, env)
    except TimeoutError:
        pass
    except (httpx.HTTPError, httpx.InvalidURL, FeedError, ValueError, KeyError) as exc:
        log(out_dir, env, f"connect {n} failed: {_failure_text(exc)}")
        return False
    got = tally.records - before
    log(out_dir, env, f"connect {n} ended, {got} records")
    return got > 0


async def main(out_dir: Path, end_text: str, env: Env | None = None) -> int:
    """Record until END_UTC and return the exit code: 0 with at least one record, 1 with none (also when END is past)."""
    env = env or Env()
    end = parse_end_utc(end_text)
    out_dir.mkdir(parents=True, exist_ok=True)
    tally = Tally()
    connects, failures = 0, 0
    try:
        if end <= env.now():
            # A past end time ends the run at once. Say so, because exit 1 alone looks like a feed that gave nothing.
            log(out_dir, env, "stop: the end time is not after the start")
            print(f"record_feed.py: the end time {end.isoformat()} is not after the start", file=sys.stderr)
            return 1
        # Bound: at most MAX_CONNECTS passes, and a pass starts only before END.
        for n in range(1, MAX_CONNECTS + 1):
            if env.now() >= end:
                break
            connects = n
            failures = 0 if await _attempt(n, out_dir, end, tally, env) else failures + 1
            if tally.raw_bytes > env.max_raw_bytes:
                log(out_dir, env, "stop: byte cap")
                break
            remaining = (end - env.now()).total_seconds()
            if remaining > 0:
                await env.sleep(min(BACKOFF_BASE_S * 2 ** max(failures - 1, 0), BACKOFF_CAP_S, remaining))
    finally:
        # An error that ends the loop still leaves the counts. A failure of this write chains to that first error.
        _write_summary(out_dir, env, connects, tally, end_text)
    return 0 if tally.records else 1


def _write_summary(out_dir: Path, env: Env, connects: int, tally: Tally, end_text: str) -> None:
    summary = {"connects": connects, "records": tally.records, "feed_counts": dict(tally.feed_counts), "end": end_text}
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    log(out_dir, env, f"done: {connects} connects, {tally.records} records")


def check_label(label: str) -> str:
    """Return the label. Raise ValueError unless it is a launchd label (`fullmatch`, so a final line feed fails)."""
    if not LABEL_PATTERN.fullmatch(label):
        raise ValueError(BAD_LABEL)
    return label


def _label_argument(text: str) -> str:
    """The argparse check of the job label: a bad label ends the command line with exit 2."""
    try:
        return check_label(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _run_launchctl(argv: list[str]) -> None:
    subprocess.run(argv, check=False, timeout=BOOTOUT_TIMEOUT_S)  # noqa: S603 - fixed program and a label from our own job


def _plist_path(label: str, home: Path | None = None) -> Path:
    return (home or Path.home()) / "Library" / "LaunchAgents" / f"{label}.plist"


def _bootout_argv(label: str, uid: int | None = None) -> list[str]:
    return [LAUNCHCTL, "bootout", f"gui/{os.getuid() if uid is None else uid}/{label}"]


def _step_failed(step: str, exc: Exception) -> bool:
    """Write one line to stderr that names the step and the exception type. Return False, the result of a failed step."""
    print(f"record_feed.py: job removal step '{step}' failed: {type(exc).__name__}", file=sys.stderr)
    return False


def _bootout(run: Callable[[list[str]], object], label: str, uid: int | None) -> bool:
    """Take the job out of launchd. Return False after a failure, and never raise an Exception.

    The call runs in a `finally` block, so an exception in flight must stay the one that reaches the caller. A failure
    gives one stderr line. A stderr that is closed cannot take that line: a broken pipe raises OSError and a stream that
    Python closed raises ValueError, so both errors of the write are dropped.
    """
    try:
        run(_bootout_argv(label, uid))
    except Exception as exc:
        with contextlib.suppress(OSError, ValueError):
            _step_failed("boot the job out", exc)
        return False
    return True


def remove_job(
    out_dir: Path,
    label: str,
    env: Env | None = None,
    *,
    home: Path | None = None,
    run: Callable[[list[str]], object] = _run_launchctl,
    uid: int | None = None,
) -> bool:
    """Delete the job's property list, log the removal, then take the job out of launchd.

    The bootout stops this process, so it is the last act in each case: a failed delete or a failed log line goes to
    stderr (the step and the exception type), and the bootout still runs. Return False after such a failure, else True.
    A failed bootout (an Exception from the runner) gives one stderr line and the result False. It never replaces an
    exception in flight.
    The bootout runs in a `finally` block, so it also runs when a step raises an exception that is not an OSError
    (for example the home lookup on a host with no home folder) or when the stderr line of a failed step raises. That
    exception then goes on to the caller.
    A test gives `home`, `run` and `uid`. Raise ValueError for a label that is not a launchd label, before any file
    or program is touched.
    """
    check_label(label)
    done = True
    try:
        try:
            _plist_path(label, home).unlink(missing_ok=True)
        except OSError as exc:
            done = _step_failed("delete the property list", exc)
        try:
            log(out_dir, env or Env(), f"job {label} removes itself")
        except OSError as exc:
            done = _step_failed("write the log line", exc)
    finally:
        booted = _bootout(run, label, uid)
    return done and booted


def _parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="record_feed.py", description="Record the free F1 live-timing feed.")
    parser.add_argument("out_dir", metavar="OUT_DIR", type=Path)
    parser.add_argument(
        "end_utc", metavar="END_UTC", type=_end_argument, help="stop time like 2026-12-05T15:30:00 (UTC, no offset)"
    )
    parser.add_argument(
        "--remove-job", metavar="LABEL", type=_label_argument, default=None, help="remove this launchd job at the end"
    )
    parser.add_argument("--dry-run", action="store_true", help="print the plan and change nothing")
    return parser.parse_args(argv)


def _delete_plan_line(label: str) -> str:
    """The plan line of the delete step. A host with no home folder cannot name the file, and a dry run must still work."""
    try:
        return f"remove job: delete {_plist_path(label)}"
    except RuntimeError:
        return "remove job: the home folder is unknown, so the property list cannot be named"


def _plan_text(args: argparse.Namespace) -> str:
    """The plan of a run, as the lines that `--dry-run` prints."""
    lines = [
        "dry run: no request is sent, no file is made and no program runs",
        f"out dir: {args.out_dir}",
        f"end: {parse_end_utc(args.end_utc).isoformat()}",
        f"max connects: {MAX_CONNECTS}",
        f"max raw bytes: {MAX_RAW_BYTES}",
    ]
    if args.remove_job:
        lines.append(_delete_plan_line(args.remove_job))
        lines.append(f"remove job: run {shlex.join(_bootout_argv(args.remove_job))}")
    return "\n".join(lines)


def _removal_worked(remove: Callable[[Path, str], object], out_dir: Path, label: str) -> bool:
    """Run the job removal. A raise goes to stderr with its traceback. Only the result True counts as a removal that worked."""
    try:
        return remove(out_dir, label) is True
    except Exception:
        traceback.print_exc()
        return False


def cli(argv: list[str], env: Env | None = None, *, remove: Callable[[Path, str], object] = remove_job) -> int:
    """Run the command line and return the exit code. A bad command line exits 2 inside argparse.

    With `--dry-run` it prints the plan and returns 0 before any other act. An error that stops `main` goes to
    stderr with its traceback, and the code is 3. The job removal is the last act on each exit path, also for a
    KeyboardInterrupt (that one goes on to the caller), because the bootout stops this process. The code is 3
    when the removal fails. A blocked name lookup leaves one daemon thread behind and does not hold the run past its end.
    """
    args = _parse(argv)
    if args.dry_run:
        print(_plan_text(args))
        return 0
    code = 3
    try:
        code = jobloop.run(main(args.out_dir, args.end_utc, env))
    except Exception:
        traceback.print_exc()
    finally:
        if args.remove_job and not _removal_worked(remove, args.out_dir, args.remove_job):
            code = 3
    return code


if __name__ == "__main__":
    sys.exit(cli(sys.argv[1:]))
