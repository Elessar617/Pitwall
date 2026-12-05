#!/usr/bin/env python3
"""Derive the pins of SPEC 25 from the tracked Qualifying switch fixture.

The script reads the fixture with its own simple loops and imports nothing of pitwall, so it is independent of
the code that the tests check. Each pin prints as expected (the value that the tests use) and derived (from the
fixture). The last line is `MATCH VERDICT: SUCCESS` when every pin matches.
"""

import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURE = REPO_ROOT / "tests/fixtures/f1feed/qualifying-switch-trimmed.txt"
SUCCESS = "MATCH VERDICT: SUCCESS"
FAILED = "MATCH VERDICT: FAILED"
DASH = "\u2014"
NO_RECORD = "the fixture has no record that passes the test"

# The pins. A record number counts the lines of the fixture from 1. The planner measured the first two pins.
EXPECTED: dict[str, Any] = {
    "fixture lines": 91,
    "fixture bytes": 140744,
    "snapshot SessionInfo key": 11431,
    "snapshot SessionInfo name": "Practice 3",
    "snapshot cars": 22,
    "snapshot race-control messages": 63,
    "switch SessionInfo record": 3,
    "switch SessionInfo key": 11432,
    "TimingData key frame record": 8,
    "TimingData rebuild record": 13,
    "rebuild cars": 22,
    "RaceControlMessages key frame record": 53,
    "key frame message": "GREEN LIGHT - PIT EXIT OPEN",
    "cars with a pit count after the switch": 22,
    "last pit count of each car": {
        1: 1,
        3: 1,
        5: 1,
        6: 1,
        10: 1,
        11: 2,
        12: 2,
        14: 2,
        16: 1,
        18: 2,
        23: 2,
        27: 1,
        30: 1,
        41: 1,
        43: 1,
        44: 1,
        51: 3,
        55: 2,
        63: 2,
        77: 2,
        81: 1,
        87: 1,
    },
    "pit count total": 32,
    "race-control messages after the switch": 8,
    "Practice 3 last lap cells": [
        "1:41.570",
        "1:47.797",
        "1:49.108",
        "1:52.403",
        "2:01.583",
        "2:03.325",
        "2:05.448",
        "2:07.788",
        "2:08.353",
        "2:08.959",
        "2:10.033",
        "2:11.467",
        "2:13.159",
        "2:14.096",
        "2:14.381",
        "2:14.495",
        "2:15.252",
        "2:18.119",
        "2:23.155",
        "2:26.246",
        "2:26.968",
        "2:30.189",
    ],
    # The rebuild lines hold no top-level gap field, so each car shows a dash for its interval and its gap.
    "rebuild cells by position": [(str(place), DASH, DASH) for place in range(1, 23)],
    "first pit count record of car 12": 91,
}


def lap_cell(text: str) -> str:
    """Return the tower cell of a lap time such as `2:14.495`: whole milliseconds, then minutes and seconds."""
    minutes, _, rest = text.rpartition(":")
    seconds, _, fraction = rest.partition(".")
    millis = (int(minutes or 0) * 60 + int(seconds)) * 1000 + int(fraction.ljust(3, "0"))
    return f"{millis // 60000}:{millis % 60000 // 1000:02d}.{millis % 1000:03d}"


def gap_cell(value: Any) -> str:
    """Return the tower cell of a gap or an interval. A missing value, an empty text and zero show as a dash."""
    if not isinstance(value, str) or not value.strip():
        return DASH
    number = value.strip().lstrip("+")
    if number.replace(".", "", 1).isdigit():
        return DASH if float(number) == 0.0 else f"+{float(number):.3f}"
    return value.strip()


def last_lap_cells(lines: dict[str, Any]) -> list[str]:
    """Return the sorted last lap cells of the cars whose LastLapTime has a value."""
    values = (body.get("LastLapTime", {}).get("Value") for body in lines.values())
    return sorted(lap_cell(value) for value in values if value)


def cells_by_position(lines: dict[str, Any]) -> list[tuple[str, str, str]]:
    """Return (position, interval cell, gap cell) of each car, in position order. Practice and Qualifying fields."""
    rows = [
        (int(body["Position"]), gap_cell(body.get("TimeDiffToPositionAhead")), gap_cell(body.get("TimeDiffToFastest")))
        for body in lines.values()
    ]
    return [(str(position), interval, gap) for position, interval, gap in sorted(rows)]


def read_lines() -> list[str]:
    """Return the lines of the fixture."""
    return FIXTURE.read_text(encoding="utf-8").splitlines()


def feed_records(lines: list[str]) -> list[tuple[int, str, Any]]:
    """Return (record number, topic, change) for each type 1 record of the fixture. The number counts from 1."""
    found = []
    # Bound: one pass over the finite list of lines.
    for number, line in enumerate(lines, start=1):
        record = json.loads(line)
        if record.get("type") == 1:
            found.append((number, record["arguments"][0], record["arguments"][1]))
    return found


def pit_counts(records: list[tuple[int, str, Any]], after: int) -> dict[int, list[tuple[int, int]]]:
    """Return the (record number, count) pairs of NumberOfPitStops for each car, for records after `after`."""
    found: dict[int, list[tuple[int, int]]] = {}
    # Bound: one pass over the records, and one pass over the Lines of each.
    for number, topic, change in records:
        if topic != "TimingData" or number <= after:
            continue
        for car, body in change.get("Lines", {}).items():
            if isinstance(body, dict) and "NumberOfPitStops" in body:
                found.setdefault(int(car), []).append((number, body["NumberOfPitStops"]))
    return found


def messages_after(records: list[tuple[int, str, Any]], after: int) -> int:
    """Return the number of race-control messages that the records after `after` hold. The feed sends a list or a dict by index."""
    total = 0
    # Bound: one pass over the records.
    for number, topic, change in records:
        if topic == "RaceControlMessages" and number > after:
            total += len(change["Messages"])
    return total


def first_number(records: list[tuple[int, str, Any]], wanted: str, test: Any) -> int:
    """Return the number of the first record of the topic whose change passes the test."""
    # Bound: one pass over the finite list of records.
    for number, topic, change in records:
        if topic == wanted and test(change):
            return number
    raise SystemExit(NO_RECORD)


def derive_pins(lines: list[str]) -> dict[str, Any]:
    """Return the derived value of each pin of EXPECTED."""
    snapshot = json.loads(lines[1])["result"]
    records = feed_records(lines)
    switch = first_number(records, "SessionInfo", lambda change: change.get("Key") != snapshot["SessionInfo"]["Key"])
    timing_kf = first_number(records, "TimingData", lambda change: change.get("_kf") is True)
    rebuild = first_number(records, "TimingData", lambda change: bool(change.get("Lines")))
    messages_kf = first_number(records, "RaceControlMessages", lambda change: change.get("_kf") is True)
    counts = pit_counts(records, switch)
    by_number = {number: change for number, _, change in records}
    return {
        "fixture lines": len(lines),
        "fixture bytes": FIXTURE.stat().st_size,
        "snapshot SessionInfo key": snapshot["SessionInfo"]["Key"],
        "snapshot SessionInfo name": snapshot["SessionInfo"]["Name"],
        "snapshot cars": len(snapshot["TimingData"]["Lines"]),
        "snapshot race-control messages": len(snapshot["RaceControlMessages"]["Messages"]),
        "switch SessionInfo record": switch,
        "switch SessionInfo key": by_number[switch]["Key"],
        "TimingData key frame record": timing_kf,
        "TimingData rebuild record": rebuild,
        "rebuild cars": len(by_number[rebuild]["Lines"]),
        "RaceControlMessages key frame record": messages_kf,
        "key frame message": by_number[messages_kf]["Messages"][0]["Message"],
        "cars with a pit count after the switch": len(counts),
        "last pit count of each car": {car: pairs[-1][1] for car, pairs in sorted(counts.items())},
        "pit count total": sum(pairs[-1][1] for pairs in counts.values()),
        "race-control messages after the switch": messages_after(records, switch),
        "Practice 3 last lap cells": last_lap_cells(snapshot["TimingData"]["Lines"]),
        "rebuild cells by position": cells_by_position(by_number[rebuild]["Lines"]),
        "first pit count record of car 12": counts[12][0][0],
    }


def compare(expected: dict[str, Any], derived: dict[str, Any]) -> tuple[list[str], bool]:
    """Return one printed line for each pin, and True when expected and derived agree for every pin."""
    lines = []
    all_match = True
    # Bound: one pass over the pins of EXPECTED.
    for name, want in expected.items():
        got = derived.get(name)
        match = want == got
        all_match = all_match and match
        lines.append(f"{'OK  ' if match else 'DIFF'} {name}\n  expected: {want}\n  derived:  {got}")
    return lines, all_match


def main() -> int:
    lines, all_match = compare(EXPECTED, derive_pins(read_lines()))
    print("\n".join(lines))
    print(SUCCESS if all_match else FAILED)
    return 0 if all_match else 1


if __name__ == "__main__":
    sys.exit(main())
