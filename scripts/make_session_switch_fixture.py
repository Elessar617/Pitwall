#!/usr/bin/env python3
"""Trim a raw recording of the free F1 live-timing feed into the session switch fixture.

Usage: make_session_switch_fixture.py RAW [--out OUT]

RAW holds one record on each line. The trim rule keeps line 1 (the handshake answer), line 2 (the snapshot),
every feed record with a stamp at or before BURST_END (the switch burst), every SessionInfo, TrackStatus and
RaceControlMessages record with a stamp at or before LAST_STAMP, and every TimingData record with a stamp after
BURST_END and at or before LAST_STAMP whose Lines hold a driver body with a NumberOfPitStops key.
Stamps compare as times, never as text. The original order stays. The rule has a fixed last stamp, so a file
that only grows gives the same bytes before and after it grows.
The script refuses an input whose first two lines are not a handshake answer and a type 3 snapshot with a dict
result. It refuses an --out path that is a symlink or that is the input file. It writes through a temporary file.
Exit codes: 0 success, 2 the --out path is refused, 3 the input cannot be read or has a bad line.
"""

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

DEFAULT_OUT = Path("tests/fixtures/f1feed/qualifying-switch-trimmed.txt")
EXIT_OK = 0
EXIT_USAGE = 2
EXIT_SOURCE = 3
PREFIX = "make_session_switch_fixture: "

LAST_STAMP = datetime.fromisoformat("2026-12-05T14:18:27.373Z")
BURST_END = datetime.fromisoformat("2026-12-05T13:55:00Z")
HEADER_LINES = 2
TIMING_TOPIC = "TimingData"
ALWAYS_TOPICS = frozenset({"SessionInfo", "TrackStatus", "RaceControlMessages"})
PIT_KEY = "NumberOfPitStops"

BAD_LINE = "a line of the input is not JSON, or is a feed record with no topic or no stamp"
BAD_HEADER = "the first two lines of the input are not a handshake answer and a snapshot"
BAD_OUT = "--out must not be a symlink or the input file"
BAD_INPUT = "cannot read the input file"


class SourceError(Exception):
    """The input has a line, or a header, that the script cannot read. The text of the error says which."""


def _load(line: str, reason: str = BAD_LINE) -> Any:
    """Return the parsed JSON of a line. Raise SourceError(reason) for text that json refuses, also a text nested too deep.

    The raise is after the except block, so the error holds no context.
    """
    failed = False
    value: Any = None
    try:
        value = json.loads(line)
    except (ValueError, RecursionError):
        failed = True
    if failed:
        raise SourceError(reason)
    return value


def _stamp_of(value: Any) -> datetime:
    """Return the aware time of a stamp. Python 3.13 reads 0 to 7 fraction digits, as the client of the product does.

    Raise SourceError for a value that is no text, no time, or a time with no zone, so that no compare mixes both kinds.
    """
    stamp: datetime | None = None
    if isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value)
        except ValueError:
            stamp = None
    if stamp is None or stamp.tzinfo is None:
        raise SourceError(BAD_LINE)
    return stamp


def classify(line: str) -> tuple[int | None, str | None, datetime | None]:
    """Return the record type of a line, and the topic and the stamp of a type 1 feed record.

    A line that is no feed record gives None for the topic and the stamp. Raise SourceError for a line that is not
    JSON, and for a feed record with no topic, a topic that is no text, or no valid stamp.
    """
    record = _load(line)
    if not isinstance(record, dict):
        return None, None, None
    kind = record.get("type")
    if kind != 1 or record.get("target") != "feed":
        return kind, None, None
    arguments = record.get("arguments")
    if not isinstance(arguments, list) or len(arguments) < 3 or not isinstance(arguments[0], str):
        raise SourceError(BAD_LINE)
    return 1, arguments[0], _stamp_of(arguments[2])


def check_header(lines: list[str]) -> None:
    """Raise SourceError unless line 1 is a handshake answer and line 2 is a type 3 record with a dict result."""
    if len(lines) < HEADER_LINES:
        raise SourceError(BAD_HEADER)
    handshake, snapshot = _load(lines[0], BAD_HEADER), _load(lines[1], BAD_HEADER)
    if not isinstance(handshake, dict) or "type" in handshake or "error" in handshake:
        raise SourceError(BAD_HEADER)
    if not isinstance(snapshot, dict) or snapshot.get("type") != 3 or not isinstance(snapshot.get("result"), dict):
        raise SourceError(BAD_HEADER)


def _has_pit_count(line: str) -> bool:
    """Return True when a TimingData record holds a driver body with a NumberOfPitStops key."""
    arguments = json.loads(line)["arguments"]
    lines = arguments[1].get("Lines") if isinstance(arguments[1], dict) else None
    return isinstance(lines, dict) and any(isinstance(body, dict) and PIT_KEY in body for body in lines.values())


def _is_kept(line: str, topic: str, stamp: datetime) -> bool:
    """Return True when the trim rule keeps a feed record of this topic and stamp."""
    if stamp <= BURST_END:
        return True
    if stamp > LAST_STAMP:
        return False
    return topic in ALWAYS_TOPICS or (topic == TIMING_TOPIC and _has_pit_count(line))


def trim(lines: list[str]) -> list[str]:
    """Return the lines that the trim rule keeps, in their original order.

    The pass classifies every line after the first two, so a bad body line is reported first. Then the first two
    lines are checked. Raise SourceError for a line that cannot be read or a header that is not a handshake answer
    and a snapshot.
    Bound: one pass over the finite list.
    """
    kept = list(lines[:HEADER_LINES])
    for line in lines[HEADER_LINES:]:
        kind, topic, stamp = classify(line) if line.strip() else (None, None, None)
        if kind == 1 and topic is not None and stamp is not None and _is_kept(line, topic, stamp):
            kept.append(line)
    check_header(lines)
    return kept


def _out_is_refused(raw: Path, out: Path) -> bool:
    """Return True when out is a symlink (also a dangling one) or the same file as the input, by path or hard link."""
    return out.is_symlink() or (out.exists() and out.samefile(raw))


def _write(out: Path, text: str) -> None:
    """Write the text through a temporary file in the folder of out, and move it to out in one step."""
    out.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=out.parent, prefix=f".{out.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
        os.replace(name, out)
    finally:
        Path(name).unlink(missing_ok=True)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Trim a raw feed recording into the session switch fixture.")
    parser.add_argument("raw", type=Path)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    try:
        # Split at line feeds only, as the recorder writes the file: splitlines would also cut at U+0085, U+2028 and U+2029.
        # `newline=""` turns the newline translation off, so a carriage return stays inside its record.
        with args.raw.open(encoding="utf-8", newline="") as stream:
            trimmed = trim(stream.read().removesuffix("\n").split("\n"))
    except (OSError, UnicodeDecodeError):
        print(f"{PREFIX}{BAD_INPUT}", file=sys.stderr)
        return EXIT_SOURCE
    except SourceError as error:
        print(f"{PREFIX}{error}", file=sys.stderr)
        return EXIT_SOURCE
    if _out_is_refused(args.raw, args.out):
        print(f"{PREFIX}{BAD_OUT}", file=sys.stderr)
        return EXIT_USAGE
    text = "".join(f"{line}\n" for line in trimmed)
    _write(args.out, text)
    print(f"lines={len(trimmed)} bytes={len(text.encode())}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
