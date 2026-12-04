#!/usr/bin/env python3
"""Derive the pins of SPEC 23 criteria 4 to 6 from the Practice 2 fixture, and compare them with the package.

The derivation reads the fixture with its own simple loop and imports nothing of pitwall. Only the comparison
step imports the package. Each pin prints as expected (from the SPEC), derived (from the fixture) and package
(from pitwall.feedsource). The last line is `MATCH VERDICT: SUCCESS` when all three agree for every pin.
"""

import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURE = REPO_ROOT / "tests/fixtures/f1feed/practice-2-trimmed.txt"
SUCCESS = "MATCH VERDICT: SUCCESS"
FAILED = "MATCH VERDICT: FAILED"
NO_SNAPSHOT = "the fixture has no snapshot line"

# The pins of the SPEC. A stint is (stint number, compound, first lap, last lap, tyre age at start).
# A row is (position, driver number, interval, gap, last lap in seconds, laps, pit stops).
EXPECTED: dict[str, Any] = {
    "driver count": 22,
    "driver 1": ("NOR", "Lando NORRIS", "McLaren", "F47600"),
    "driver 44": ("HAM", "ED1131"),
    "stints of driver 1": [(1, "MEDIUM", 1, 7, 0), (2, "SOFT", 8, 10, 0), (3, "SOFT", 11, 16, 3)],
    "stints of driver 44": [
        (1, "MEDIUM", 1, 4, 0),
        (2, "MEDIUM", 5, 7, 4),
        (3, "SOFT", 8, 13, 0),
        (4, "SOFT", 14, 14, 6),
    ],
    "row of position 1": (1, 1, None, None, 89.51, 17, 2),
    "row of position 2": (2, 3, 0.141, 0.141, 89.438, 18, 2),
    "row of position 3": (3, 63, 0.451, 0.592, 385.327, 18, 4),
    "row of position 22": (22, 18, 0.153, 2.805, 131.32, 21, 2),
}


def read_snapshot() -> dict[str, Any]:
    """Return the snapshot of the fixture: record 2, the second line. Bound: the loop stops at line 2."""
    with FIXTURE.open(encoding="utf-8") as lines:
        for number, line in enumerate(lines, start=1):
            if number == 2:
                return json.loads(line)["result"]
    raise SystemExit(NO_SNAPSHOT)


def gap_of(text: str) -> float | None:
    """Return a gap such as `+0.141` as a number, and an empty text as None."""
    return float(text.lstrip("+")) if text else None


def lap_time_of(text: str) -> float:
    """Return a lap time such as `1:29.510` in seconds, from whole milliseconds."""
    minutes, _, rest = text.rpartition(":")
    seconds, _, fraction = rest.partition(".")
    return ((int(minutes or 0) * 60 + int(seconds)) * 1000 + int(fraction)) / 1000


def derive_drivers(snapshot: dict[str, Any]) -> dict[int, tuple[str, str, str, str]]:
    """Return (code, name, team, colour) for each DriverList entry that has a code, a name and a team."""
    found = {}
    # Bound: one pass over the entries of the DriverList of the snapshot.
    for key, entry in snapshot["DriverList"].items():
        if not key.isdigit() or not isinstance(entry, dict):
            continue
        fields = [entry.get(name) for name in ("Tla", "FullName", "TeamName")]
        if all(isinstance(field, str) and field for field in fields):
            found[int(key)] = (fields[0], fields[1], fields[2], entry.get("TeamColour"))
    return found


def derive_stints(snapshot: dict[str, Any], number: int) -> list[tuple[int, str, int, int, int]]:
    """Return the stints of one driver. A stint lasts max(1, TotalLaps - StartLaps) laps."""
    first_lap = 1
    found = []
    # Bound: one pass over the stints of one driver.
    for index, stint in enumerate(snapshot["TimingAppData"]["Lines"][str(number)]["Stints"], start=1):
        laps = max(1, stint["TotalLaps"] - stint["StartLaps"])
        found.append((index, stint["Compound"], first_lap, first_lap + laps - 1, stint["StartLaps"]))
        first_lap += laps
    return found


def derive_rows(snapshot: dict[str, Any]) -> dict[int, tuple[Any, ...]]:
    """Return the row of each position, read with the practice rule: gaps from the two TimeDiff fields."""
    rows = {}
    # Bound: one pass over the timing lines of the snapshot.
    for key, line in snapshot["TimingData"]["Lines"].items():
        position = int(line["Position"])
        rows[position] = (
            position,
            int(key),
            gap_of(line["TimeDiffToPositionAhead"]),
            gap_of(line["TimeDiffToFastest"]),
            lap_time_of(line["LastLapTime"]["Value"]),
            line["NumberOfLaps"],
            line["NumberOfPitStops"],
        )
    return rows


def derive_pins(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Return the derived value of each pin of EXPECTED."""
    drivers = derive_drivers(snapshot)
    rows = derive_rows(snapshot)
    return {
        "driver count": len(drivers),
        "driver 1": drivers[1],
        "driver 44": (drivers[44][0], drivers[44][3]),
        "stints of driver 1": derive_stints(snapshot, 1),
        "stints of driver 44": derive_stints(snapshot, 44),
        **{f"row of position {place}": rows[place] for place in (1, 2, 3, 22)},
    }


def package_pins(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Return the value of each pin from pitwall.feedsource. This is the only function that imports the package."""
    # The imports sit here on purpose: the derivation above must not import the package.
    from pitwall.f1feed import DEFAULT_TOPICS
    from pitwall.f1feed.merge import start_state
    from pitwall.feedsource.mapping import driver_row, drivers_from_state, stints_from_state

    state = start_state(snapshot, DEFAULT_TOPICS)
    drivers = {d.driver_number: d for d in drivers_from_state(state).items}
    stints = stints_from_state(state).items

    def stints_of(number: int) -> list[tuple[int, str | None, int, int, int | None]]:
        return [
            (s.stint_number, s.compound, s.lap_start, s.lap_end, s.tyre_age_at_start)
            for s in stints
            if s.driver_number == number
        ]

    rows = {}
    for key, line in state.topics["TimingData"]["Lines"].items():
        row = driver_row(line, "practice")
        rows[row.position] = (row.position, int(key), row.interval, row.gap, row.last_lap, row.laps, row.pits)
    first, ham = drivers[1], drivers[44]
    return {
        "driver count": len(drivers),
        "driver 1": (first.name_acronym, first.full_name, first.team_name, first.team_colour),
        "driver 44": (ham.name_acronym, ham.team_colour),
        "stints of driver 1": stints_of(1),
        "stints of driver 44": stints_of(44),
        **{f"row of position {place}": rows[place] for place in (1, 2, 3, 22)},
    }


def compare(expected: dict[str, Any], derived: dict[str, Any], package: dict[str, Any]) -> tuple[list[str], bool]:
    """Return one printed line for each pin, and True when all three values agree for every pin."""
    lines = []
    all_match = True
    # Bound: one pass over the pins of EXPECTED.
    for name, want in expected.items():
        got, from_package = derived.get(name), package.get(name)
        match = want == got == from_package
        all_match = all_match and match
        lines.append(
            f"{'OK  ' if match else 'DIFF'} {name}\n  expected: {want}\n  derived:  {got}\n  package:  {from_package}"
        )
    return lines, all_match


def main() -> int:
    snapshot = read_snapshot()
    lines, all_match = compare(EXPECTED, derive_pins(snapshot), package_pins(snapshot))
    print("\n".join(lines))
    print(SUCCESS if all_match else FAILED)
    return 0 if all_match else 1


if __name__ == "__main__":
    sys.exit(main())
