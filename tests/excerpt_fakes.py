"""Helpers for the tests of scripts/make_openf1_excerpt.py: a small made-up capture and checks."""

import json
from pathlib import Path

import make_openf1_excerpt as mod

PREFIX = "make_openf1_excerpt: "


def _lap(drv: int | None, ts: str | None, tag: str) -> dict:
    return {"driver_number": drv, "date_start": ts, "tag": tag}


def _at(drv: int | None, ts: str | None, tag: str = "") -> dict:
    return {"driver_number": drv, "date": ts, "tag": tag}


def capture(root: Path) -> Path:
    """Write a small capture with records before, inside and after each window."""
    src = root / "capture"
    src.mkdir()
    streams = {
        "drivers.json": [{"driver_number": 1}, {"driver_number": 2}],
        "stints.json": [{"stint": 1}],
        "laps.json": [
            _lap(1, "2026-05-24T20:29:00+00:00", "old"),
            _lap(2, "2026-05-24T20:29:10+00:00", "seed2"),
            _lap(1, "2026-05-24T20:29:30+00:00", "seed1"),
            _lap(1, "2026-05-24T20:30:10+00:00", "inside"),
            _lap(1, "2026-05-24T20:31:00+00:00", "at-end"),
            _lap(None, "2026-05-24T20:29:59+00:00", "no-driver"),
            _lap(3, None, "no-date"),
            _lap(4, "2026-05-24T20:29:00+00:00", "tie-a"),
            _lap(4, "2026-05-24T20:29:00+00:00", "tie-b"),
            _lap(2, "2026-05-24T20:30:00+00:00", "at-start"),
            _lap(5, "2026-05-24T20:29:20+00:00", "newer"),
            _lap(5, "2026-05-24T20:29:10+00:00", "older"),
        ],
        "position.json": [_at(1, "2026-05-24T20:29:00+00:00", "seed"), _at(1, "2026-05-24T20:30:30+00:00", "in")],
        "intervals.json": [
            _at(1, "2026-05-24T20:29:59+00:00", "before"),
            _at(1, "2026-05-24T20:30:00+00:00", "at-start"),
            _at(1, "2026-05-24T20:31:00+00:00", "at-end"),
        ],
        "pit.json": [_at(1, "2026-05-24T20:30:20+00:00", "in"), _at(1, "2026-05-24T20:29:20+00:00", "before")],
        "race_control.json": [_at(None, "2026-05-24T20:30:40+00:00", "in")],
        "location_driver1.json": [
            _at(1, "2026-05-24T20:29:40+00:00", "seed"),
            _at(1, "2026-05-24T20:31:30+00:00", "late-in"),
            _at(1, "2026-05-24T20:32:30+00:00", "at-end"),
        ],
        "location_all_raw.json": [
            _at(2, "2026-05-24T20:30:02+00:00", "d2-tie"),
            _at(1, "2026-05-24T20:30:01.100000+00:00", "d1-second-1"),
            _at(1, "2026-05-24T20:30:00.700000+00:00", "d1-dup"),
            _at(1, "2026-05-24T20:30:00.200000+00:00", "d1-first"),
            _at(1, "2026-05-24T20:29:55+00:00", "d1-seed-late"),
            _at(1, "2026-05-24T20:29:50+00:00", "d1-seed-early"),
            _at(2, "2026-05-24T20:30:00.500000+00:00", "d2-first"),
            _at(2, "2026-05-24T20:32:30+00:00", "d2-at-end"),
            _at(1, "2026-05-24T20:30:02+00:00", "d1-tie"),
            _at(3, "2026-05-24T20:29:00+00:00", "d3-seed"),
            _at(3, "2026-05-24T20:30:00+00:00", "d3-at-start"),
            _at(None, "2026-05-24T20:30:00+00:00", "no-driver"),
        ],
    }
    for name, records in streams.items():
        (src / name).write_text(json.dumps(records), encoding="utf-8")
    return src


def tags(path: Path) -> list[str]:
    return [r["tag"] for r in json.loads(path.read_text(encoding="utf-8"))]


def fail_line(err: str) -> str:
    """The one stderr line, without the prefix."""
    lines = err.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith(PREFIX)
    assert "Traceback" not in err
    return lines[0][len(PREFIX) :]


def snapshot(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in folder.iterdir()}


def run(src: Path, dest: Path, *flags: str) -> int:
    return mod.main(["--source", str(src), "--dest", str(dest), *flags])
