#!/usr/bin/env python3
"""Trim a raw recording of the free F1 live-timing feed into the tracked test fixture.

Usage: make_f1feed_fixture.py RAW [--out OUT] [--verdict]

RAW holds one record on each line (the output of the recorder in lab/04). The trim rule keeps line 1
(the handshake answer), line 2 (the full snapshot), the first 3 type 6 pings, every type 1 record whose
topic is not TimingData, and the first 200 type 1 TimingData records. The original order stays.
The output is the same on each run. With --verdict the script writes no file. It replays the trimmed
records with its own simple merge loop and prints each pinned value as expected and derived.
The script refuses an input whose first two lines are not a handshake answer and a type 3 snapshot with a dict
result. It refuses an --out path that is a symlink, the input file, or something else that is no plain file. It writes
--out in one step, so a failed write leaves the old file as it was.
Exit codes: 0 success, 1 a pinned value differs, 2 --out is refused or cannot be written, 3 the input cannot be read or
has a bad line.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

# Only the write comes from the app. The merge below stays separate, because it checks the merge of the app.
from pitwall.jobfile import replace_file

DEFAULT_OUT = Path("tests/fixtures/f1feed/practice-2-trimmed.txt")
EXIT_OK = 0
EXIT_MISMATCH = 1
EXIT_USAGE = 2
EXIT_SOURCE = 3
PREFIX = "make_f1feed_fixture: "

KEPT_PINGS = 3
KEPT_TIMING = 200
HEADER_LINES = 2
TIMING_TOPIC = "TimingData"
# The longest list of the recording has 108 items. The merge of the app has the same limit.
MAX_LIST_ITEMS = 2_000

# Pinned values of the Practice 2 fixture. The script derives each one from the lines with its own loop.
EXPECTED = {
    "topics": 14,
    "RaceControlMessages.Messages items": 108,
    "RaceControlMessages.Messages[77] is None": True,
    "RaceControlMessages.Messages[86] is None": True,
    "PitLaneTimeCollection.PitTimes keys": ["1", "6", "23", "27", "43", "81"],
    "TimingData.Lines keys": 22,
}


BAD_LINE = "a line of the input is not JSON, or has no type"
BAD_HEADER = "the first two lines of the input are not a handshake answer and a snapshot"
BAD_OUT = "--out must be a new path or a plain file, and not a symlink or the input file"
BAD_WRITE = "cannot write --out or make its folder"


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


def classify(line: str) -> tuple[int | None, str | None]:
    """Return the record type of a line, and the topic of a type 1 record (None for other types).

    Raise SourceError for a line that is not JSON, and for a feed record with no topic or a topic that is no text.
    """
    record = _load(line)
    if not isinstance(record, dict):
        return None, None
    kind = record.get("type")
    if kind != 1 or record.get("target") != "feed":
        return kind, None
    arguments = record.get("arguments")
    if not isinstance(arguments, list) or not arguments or not isinstance(arguments[0], str):
        raise SourceError(BAD_LINE)
    return 1, arguments[0]


def check_header(lines: list[str]) -> None:
    """Raise SourceError unless line 1 is a handshake answer and line 2 is a type 3 record with a dict result."""
    if len(lines) < HEADER_LINES:
        raise SourceError(BAD_HEADER)
    handshake, snapshot = _load(lines[0], BAD_HEADER), _load(lines[1], BAD_HEADER)
    if not isinstance(handshake, dict) or "type" in handshake or "error" in handshake:
        raise SourceError(BAD_HEADER)
    if classify(lines[1])[0] != 3 or not isinstance(snapshot.get("result"), dict):
        raise SourceError(BAD_HEADER)


def trim(lines: list[str]) -> list[str]:
    """Return the lines that the trim rule keeps, in their original order.

    The pass classifies every line after the first two, so a bad body line is reported first. Then the first two
    lines are checked. Raise SourceError for a line that cannot be read or a header that is not a handshake answer
    and a snapshot.
    Bound: one pass over the finite list.
    """
    kept = list(lines[:HEADER_LINES])
    pings = timing = 0
    for line in lines[HEADER_LINES:]:
        kind, topic = classify(line) if line.strip() else (None, None)
        if kind == 6 and pings < KEPT_PINGS:
            pings += 1
        elif kind == 1 and topic != TIMING_TOPIC:
            pass
        elif kind == 1 and timing < KEPT_TIMING:
            timing += 1
        else:
            continue
        kept.append(line)
    check_header(lines)
    return kept


def _merge(old: Any, change: Any) -> Any:
    if not isinstance(change, dict):
        return change
    if isinstance(old, list):
        merged = list(old)
        for key in sorted((str(name) for name in change), key=int):
            index = int(key)
            # Bound: the list has at most MAX_LIST_ITEMS items. A list for an index of 10 digits needs 80 GB of memory.
            if not 0 <= index < MAX_LIST_ITEMS:
                raise IndexError(index)
            merged.extend([None] * (index + 1 - len(merged)))
            merged[index] = _merge(merged[index], change[key])
        return merged
    merged = dict(old) if isinstance(old, dict) else {}
    for key, value in change.items():
        if key == "_deleted":
            for gone in value:
                merged.pop(gone, None)
        else:
            merged[key] = _merge(merged.get(key), value)
    return merged


def derive(lines: list[str]) -> dict[str, Any]:
    """Replay the lines with a simple merge loop and return the derived pinned values."""
    state: dict[str, Any] = {}
    for line in lines:
        record = json.loads(line)
        if record.get("type") == 3:
            state = dict(record["result"])
        elif classify(line)[0] == 1:
            topic, change = record["arguments"][0], record["arguments"][1]
            state[topic] = _merge(state.get(topic, {}), change)
    messages = state.get("RaceControlMessages", {}).get("Messages", [])
    pit_keys = sorted(state.get("PitLaneTimeCollection", {}).get("PitTimes", {}), key=int)
    return {
        "topics": len(state),
        "RaceControlMessages.Messages items": len(messages),
        "RaceControlMessages.Messages[77] is None": len(messages) > 77 and messages[77] is None,
        "RaceControlMessages.Messages[86] is None": len(messages) > 86 and messages[86] is None,
        "PitLaneTimeCollection.PitTimes keys": pit_keys,
        "TimingData.Lines keys": len(state.get("TimingData", {}).get("Lines", {})),
    }


def verdict(lines: list[str]) -> tuple[list[str], bool]:
    """Return the report lines (expected and derived for each pinned value) and whether all of them match."""
    try:
        derived = derive(lines)
    except (AttributeError, KeyError, IndexError, TypeError, ValueError, RecursionError):
        # A change that the merge cannot use leaves each value missing, so the verdict is FAILURE.
        # The recursion limit is the bound for the depth of `_merge`.
        derived = {}
    report = [f"{name}: expected={want} derived={derived.get(name, 'missing')}" for name, want in EXPECTED.items()]
    matched = all(derived.get(name) == want for name, want in EXPECTED.items())
    report.append("MATCH VERDICT: " + ("SUCCESS" if matched else "FAILURE"))
    return report, matched


def _out_is_refused(raw: Path, out: Path) -> bool:
    """Return True when out is a symlink (also a dangling one), no plain file, or the input (by path or hard link)."""
    return out.is_symlink() or (out.exists() and (not out.is_file() or out.samefile(raw)))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Trim a raw feed recording into the test fixture.")
    parser.add_argument("raw", type=Path)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--verdict", action="store_true")
    args = parser.parse_args(argv)
    try:
        # Split at line feeds only, as the recorder writes the file: splitlines would also cut at U+0085, U+2028 and U+2029.
        # `newline=""` turns the newline translation off, so a carriage return stays inside its record.
        with args.raw.open(encoding="utf-8", newline="") as stream:
            lines = stream.read().removesuffix("\n").split("\n")
        trimmed = trim(lines)
    except (OSError, UnicodeDecodeError):
        print(f"{PREFIX}cannot read the input file", file=sys.stderr)
        return EXIT_SOURCE
    except SourceError as error:
        print(f"{PREFIX}{error}", file=sys.stderr)
        return EXIT_SOURCE
    if args.verdict:
        report, matched = verdict(trimmed)
        print("\n".join(report))
        return EXIT_OK if matched else EXIT_MISMATCH
    data = "".join(f"{line}\n" for line in trimmed).encode("utf-8")
    try:
        if _out_is_refused(args.raw, args.out):
            print(f"{PREFIX}{BAD_OUT}", file=sys.stderr)
            return EXIT_USAGE
        args.out.parent.mkdir(parents=True, exist_ok=True)
        replace_file(args.out, data, Path(__file__).stem)
    except OSError as error:  # Also from the check: in Python 3.13 it raises for a path that the user cannot reach.
        print(f"{PREFIX}{BAD_WRITE}: {error.strerror}", file=sys.stderr)
        return EXIT_USAGE
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
