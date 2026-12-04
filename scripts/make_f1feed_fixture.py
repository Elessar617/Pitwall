#!/usr/bin/env python3
"""Trim a raw recording of the free F1 live-timing feed into the tracked test fixture.

Usage: make_f1feed_fixture.py RAW [--out OUT] [--verdict]

RAW holds one record on each line (the output of the recorder in lab/04). The trim rule keeps line 1
(the handshake answer), line 2 (the full snapshot), the first 3 type 6 pings, every type 1 record whose
topic is not TimingData, and the first 200 type 1 TimingData records. The original order stays.
The output is the same on each run. With --verdict the script writes no file. It replays the trimmed
records with its own simple merge loop and prints each pinned value as expected and derived.
Exit codes: 0 success, 1 a pinned value differs, 3 the input cannot be read.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

DEFAULT_OUT = Path("tests/fixtures/f1feed/practice-2-trimmed.txt")
EXIT_OK = 0
EXIT_MISMATCH = 1
EXIT_SOURCE = 3
PREFIX = "make_f1feed_fixture: "

KEPT_PINGS = 3
KEPT_TIMING = 200
HEADER_LINES = 2
TIMING_TOPIC = "TimingData"

# Pinned values of the Practice 2 fixture. The script derives each one from the lines with its own loop.
EXPECTED = {
    "topics": 14,
    "RaceControlMessages.Messages items": 108,
    "RaceControlMessages.Messages[77] is None": True,
    "RaceControlMessages.Messages[86] is None": True,
    "PitLaneTimeCollection.PitTimes keys": ["1", "6", "23", "27", "43", "81"],
    "TimingData.Lines keys": 22,
}


class SourceError(Exception):
    """The input has a line that the script cannot read."""


def classify(line: str) -> tuple[int | None, str | None]:
    """Return the record type of a line, and the topic of a type 1 record (None for other types)."""
    try:
        record = json.loads(line)
    except ValueError:
        raise SourceError from None
    if not isinstance(record, dict):
        return None, None
    kind = record.get("type")
    if kind == 1 and record.get("target") == "feed":
        return 1, str(record["arguments"][0])
    return kind, None


def trim(lines: list[str]) -> list[str]:
    """Return the lines that the trim rule keeps, in their original order.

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
    return kept


def _merge(old: Any, change: Any) -> Any:
    if not isinstance(change, dict):
        return change
    if isinstance(old, list):
        merged = list(old)
        for key in sorted((str(name) for name in change), key=int):
            index = int(key)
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
    except (KeyError, IndexError, TypeError, ValueError):
        derived = {}
    report = [f"{name}: expected={want} derived={derived.get(name, 'missing')}" for name, want in EXPECTED.items()]
    matched = all(derived.get(name) == want for name, want in EXPECTED.items())
    report.append("MATCH VERDICT: " + ("SUCCESS" if matched else "FAILURE"))
    return report, matched


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Trim a raw feed recording into the test fixture.")
    parser.add_argument("raw", type=Path)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--verdict", action="store_true")
    args = parser.parse_args(argv)
    try:
        lines = args.raw.read_text(encoding="utf-8").splitlines()
        trimmed = trim(lines)
    except (OSError, UnicodeDecodeError):
        print(f"{PREFIX}cannot read the input file", file=sys.stderr)
        return EXIT_SOURCE
    except SourceError:
        print(f"{PREFIX}a line of the input is not JSON, or has no type", file=sys.stderr)
        return EXIT_SOURCE
    if args.verdict:
        report, matched = verdict(trimmed)
        print("\n".join(report))
        return EXIT_OK if matched else EXIT_MISMATCH
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("".join(f"{line}\n" for line in trimmed), encoding="utf-8")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
