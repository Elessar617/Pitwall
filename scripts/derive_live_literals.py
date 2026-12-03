#!/usr/bin/env python3
"""Derive live timing literals from the committed excerpt — STDLIB-ONLY."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
EXCERPT_DIR = REPO_ROOT / "tests/fixtures/openf1/1285_11291_excerpt"


def _parse_ts(value: str) -> datetime:
    """Parse ISO-8601 string to UTC datetime."""
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    dt = datetime.fromisoformat(value)
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


DATA_FILES = {
    "position": "position.json",
    "intervals": "intervals.json",
    "laps": "laps.json",
    "pit": "pit.json",
    "race_control": "race_control.json",
    "location": "location.json",
}
CURSOR_FORMAT = "%Y-%m-%dT%H:%M:%S"
# The seconds that each cursor lies behind the newest record of its stream.
CURSOR_LAG_S = {"position": 1, "intervals": 1, "laps": 241, "pit": 1, "race_control": 1, "location": 1}
EXPECTED_CURSORS = {
    "position": "2026-05-24T20:30:34",
    "intervals": "2026-05-24T20:30:58",
    "laps": "2026-05-24T20:26:52",
    "pit": "2026-05-24T20:30:46",
    "race_control": "2026-05-24T20:30:45",
    "location": "2026-05-24T20:32:28",
}
EXPECTED_DATA_HEAD = "2026-05-24T20:32:29.886000+00:00"
EXPECTED_DATA_HEAD_FORMATTED = "20:32:29"
SESSIONS_URL = "https://api.openf1.org/v1/sessions?session_key=latest"
BACKFILL_URLS = [
    "https://api.openf1.org/v1/drivers?session_key=11291",
    "https://api.openf1.org/v1/stints?session_key=11291",
    "https://api.openf1.org/v1/position?session_key=11291",
    "https://api.openf1.org/v1/intervals?session_key=11291",
    "https://api.openf1.org/v1/laps?session_key=11291",
    "https://api.openf1.org/v1/pit?session_key=11291",
    "https://api.openf1.org/v1/race_control?session_key=11291",
    "https://api.openf1.org/v1/location?session_key=11291&date%3E2026-05-24T20:28:00",
]
EXPECTED_SEQUENCE = [
    "https://api.openf1.org/v1/sessions?session_key=latest",
    "https://api.openf1.org/v1/drivers?session_key=11291",
    "https://api.openf1.org/v1/stints?session_key=11291",
    "https://api.openf1.org/v1/position?session_key=11291",
    "https://api.openf1.org/v1/intervals?session_key=11291",
    "https://api.openf1.org/v1/laps?session_key=11291",
    "https://api.openf1.org/v1/pit?session_key=11291",
    "https://api.openf1.org/v1/race_control?session_key=11291",
    "https://api.openf1.org/v1/location?session_key=11291&date%3E2026-05-24T20:28:00",
    "https://api.openf1.org/v1/position?session_key=11291&date%3E2026-05-24T20:30:34",
    "https://api.openf1.org/v1/intervals?session_key=11291&date%3E2026-05-24T20:30:58",
    "https://api.openf1.org/v1/laps?session_key=11291&date%3E2026-05-24T20:26:52",
    "https://api.openf1.org/v1/pit?session_key=11291&date%3E2026-05-24T20:30:46",
    "https://api.openf1.org/v1/race_control?session_key=11291&date%3E2026-05-24T20:30:45",
    "https://api.openf1.org/v1/location?session_key=11291&date%3E2026-05-24T20:32:28",
]


def _load_data() -> dict:
    data = {}
    for key, filename in DATA_FILES.items():
        filepath = EXCERPT_DIR / filename
        with open(filepath, encoding="utf-8") as f:
            data[key] = json.load(f)
    return data


def _newest(data: dict) -> dict[str, datetime]:
    """Newest timestamp of each stream (the laps stream uses date_start)."""
    return {
        "position": max(_parse_ts(r["date"]) for r in data["position"]),
        "intervals": max(_parse_ts(r["date"]) for r in data["intervals"]),
        "laps": max(_parse_ts(r["date_start"]) for r in data["laps"] if r.get("date_start")),
        "pit": max(_parse_ts(r["date"]) for r in data["pit"]),
        "race_control": max(_parse_ts(r["date"]) for r in data["race_control"]),
        "location": max(_parse_ts(r["date"]) for r in data["location"]),
    }


def _derive_cursors(newest: dict[str, datetime]) -> dict[str, str]:
    return {name: (newest[name] - timedelta(seconds=lag)).strftime(CURSOR_FORMAT) for name, lag in CURSOR_LAG_S.items()}


def _build_url_sequence(cursors: dict[str, str]) -> list[str]:
    steady_urls = [
        f"https://api.openf1.org/v1/{name}?session_key=11291&date%3E{cursors[name]}"
        for name in ("position", "intervals", "laps", "pit", "race_control", "location")
    ]
    return [SESSIONS_URL, *BACKFILL_URLS, *steady_urls]


def _check_cursors(cursors: dict[str, str]) -> bool:
    print("--- Derived Cursors ---")
    for name, expected in EXPECTED_CURSORS.items():
        print(f"  {name + ':':<13} {cursors[name]} (expected: {expected})")
    print()
    return all(cursors[name] == expected for name, expected in EXPECTED_CURSORS.items())


def _check_data_head(max_location: datetime) -> bool:
    print("--- Data Head ---")
    data_head_str = max_location.isoformat()
    formatted_data_head = max_location.strftime("%H:%M:%S")
    print(f"  data_head:           {data_head_str} (expected: {EXPECTED_DATA_HEAD})")
    print(f"  data_head formatted: {formatted_data_head} (expected: {EXPECTED_DATA_HEAD_FORMATTED})")
    print()
    return data_head_str == EXPECTED_DATA_HEAD and formatted_data_head == EXPECTED_DATA_HEAD_FORMATTED


def _check_location_facts(loc_dates: list[datetime]) -> bool:
    loc_span = (max(loc_dates) - min(loc_dates)).total_seconds()
    loc_count = len(loc_dates)
    loc_ready = loc_span >= 150.0 and loc_count >= 500
    print("--- Location Facts ---")
    print(f"  span:  {loc_span:.2f} s (expected: 150.14 s)")
    print(f"  count: {loc_count} (expected: 567)")
    print(f"  ready: {loc_ready} (expected: True)")
    print()
    return abs(loc_span - 150.14) <= 0.01 and loc_count == 567 and loc_ready is True


def _check_url_sequence(total_sequence: list[str]) -> bool:
    print("--- URL Sequence ---")
    for idx, url in enumerate(total_sequence):
        print(f"  {idx + 1:02d}: {url}")
    print()
    if total_sequence != EXPECTED_SEQUENCE:
        print("  [FAIL] URL sequence mismatch!")
        return False
    print("  [OK] URL sequence matches expected sequence.")
    return True


def main() -> None:
    data = _load_data()
    newest = _newest(data)
    cursors = _derive_cursors(newest)
    loc_dates = [_parse_ts(r["date"]) for r in data["location"]]
    total_sequence = _build_url_sequence(cursors)

    # Each check prints its section. No check may be skipped when an earlier one fails.
    results = [
        _check_cursors(cursors),
        _check_data_head(newest["location"]),
        _check_location_facts(loc_dates),
        _check_url_sequence(total_sequence),
    ]
    ok = all(results)
    print("MATCH VERDICT: SUCCESS" if ok else "MATCH VERDICT: FAILED")
    # The exit code carries the verdict, so a caller that does not read the text sees a mismatch.
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
