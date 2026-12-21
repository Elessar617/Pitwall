#!/usr/bin/env python3
"""Derive the data file of one circuit from a feed recording, an OpenF1 location folder and an outline file.

Usage: derive_circuit_lines.py --recording RAW --location DIR --outline FILE --lap-m M --key N --out FILE

RAW holds one feed record on each line. DIR holds the files `*location_<driver>.json` (OpenF1 points). FILE holds the
OpenF1 points of one lap. The script finds the place of each timing line with the circular median of the lap
distance of the crossings, and the reference time of each line with the median time from the line before it. Only
a line with MIN_LINE_SAMPLES crossings counts. It drops OpenF1 (0, 0) points from the location and the outline.

The output is `json.dumps(data, indent=1)` and one newline. Two runs give the same bytes. The only stdout line is
`circuit=<key> crossings=<n> drivers=<n> lines=<n> references=<n> outline_points=<n> spread_median_m=<x.x>`.
Exit codes: 0 success. 2 usage error, or an --out that is a symlink, an input file, no plain file or cannot be written.
3 an input that cannot be read or has a bad record. 4 not enough data for a valid file.
The script writes --out in one step. A refusal or a failed write leaves --out as it was and prints one line to stderr.
The script makes no network call.
"""

import argparse
import bisect
import json
import math
import os
import statistics
import sys
from datetime import datetime
from itertools import accumulate, pairwise
from pathlib import Path
from typing import Any, NoReturn

from pitwall.feedsource.livemap import crossings_of, layout_of
from pitwall.jobfile import replace_file
from pitwall.trackmodel.data import MAX_CIRCUIT_KEY, TrackDataError, parse_track

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_SOURCE = 3
EXIT_DATA = 4
PREFIX = "derive_circuit_lines: "

# The constants of the frozen model (spike 04 and 05). The golden table of the tests pins each of them.
PIT_OFFSET_M = 25.0  # a sample farther than this from the outline is in the pit lane or garage
MIN_LINE_SAMPLES = 5  # a line with fewer calibration crossings does not count
MAX_DURATION_S = 60.0  # a longer time between two lines is a stop, not a reference time
DEDUP_S = 5.0  # a second update of one line within this time is the same crossing
MAX_GAP_S = 2.0  # two location samples further apart than this give no position between them
CALIBRATION_TAIL_S = 1.0  # the calibration window ends this long after the last crossing

# Bounds of the input. The real files are about 1 MB each, and a race has 20 to 22 drivers.
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_LOCATION_FILES = 100
MAX_LINE_BYTES = 1_048_576

BAD_RECORDING = "the recording has a line that is not a feed record, or a stamp that is not a UTC time"
BAD_LOCATION = "a location or outline file is not a list of points with a date, x and y"
NO_LAYOUT = "the snapshot of the recording lists no mini-sector layout"
NO_CROSSING = "the recording holds no crossing of a mini-sector"
FEW_LINES = "fewer than 2 lines have enough crossings"
NOT_A_TRACK = "the derived data is not a valid track"
BAD_OUT = "--out must be a new path or a plain file, and not a symlink or an input file"
BAD_WRITE = "cannot write --out"
BAD_ARGUMENT = "the arguments are not valid"


class SourceError(Exception):
    """An input cannot be read or holds a bad record. The text of the error is fixed and holds no content."""


class DataError(Exception):
    """The inputs are readable, but they do not hold enough data for a valid file."""


class OneLineParser(argparse.ArgumentParser):
    """An argument parser whose error is one line on stderr and the exit code 2."""

    def error(self, message: str) -> NoReturn:
        print(f"{PREFIX}{BAD_ARGUMENT}", file=sys.stderr)
        raise SystemExit(EXIT_USAGE)


def is_origin(point: tuple[float, float, float]) -> bool:
    """Return True for the OpenF1 (0, 0) point of a lost signal. The point is (time, x, y)."""
    return point[1] == 0 and point[2] == 0


def epoch(text: Any) -> float:
    """Return the epoch seconds of an ISO 8601 text that names its UTC offset. Raise SourceError otherwise."""
    failed = False
    moment = 0.0
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        failed = parsed.tzinfo is None
        moment = parsed.timestamp()
    except (AttributeError, ValueError, OverflowError, OSError):
        failed = True
    if failed:
        raise SourceError(BAD_RECORDING)
    return moment


def finite(value: Any) -> float | None:
    """Return a finite int or float as a float. Return None for a bool, any other type, nan, inf and an int over float range."""
    if type(value) not in (int, float):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def read_json(path: Path, reason: str) -> Any:
    """Return the JSON value of a file of at most MAX_FILE_BYTES bytes, or raise SourceError(reason)."""
    failed = False
    value: Any = None
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            failed = True
        else:
            value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        failed = True
    if failed:
        raise SourceError(reason)
    return value


def read_points(path: Path) -> list[tuple[float, float, float]]:
    """Return the (time, x, y) points of a location or outline file in time order, without (0, 0) points.

    A point with no x or y is a lost signal and is skipped. A point that is not a dict with a date, or has an x or a y
    that is not a number, is a bad record. Raise SourceError.
    """
    raw = read_json(path, BAD_LOCATION)
    if not isinstance(raw, list):
        raise SourceError(BAD_LOCATION)
    points = []
    for item in raw:  # Bound: one pass over the finite list of the file.
        if not isinstance(item, dict):
            raise SourceError(BAD_LOCATION)
        x, y = item.get("x"), item.get("y")
        if x is None or y is None:
            continue
        fx, fy = finite(x), finite(y)
        if fx is None or fy is None:
            raise SourceError(BAD_LOCATION)
        points.append((epoch(item.get("date")), fx, fy))
    return sorted(point for point in points if not is_origin(point))


def read_recording(path: Path) -> tuple[Any, list[tuple[int, int, int, float]]]:
    """Return the TimingData of the last snapshot and the crossings (driver, sector, segment, time) of the changes.

    Raise SourceError for a file that cannot be read, a line that is not JSON, or a stamp that is not a UTC time.
    Bound: one pass over the lines. The file is at most MAX_FILE_BYTES and a line at most MAX_LINE_BYTES.
    """
    timing: Any = None
    crossings: list[tuple[int, int, int, float]] = []
    failed = False
    try:
        with path.open(encoding="utf-8") as handle:
            if os.fstat(handle.fileno()).st_size > MAX_FILE_BYTES:
                raise SourceError(BAD_RECORDING)
            for line in handle:
                timing = read_record(line, timing, crossings)
    except (OSError, ValueError, RecursionError):
        failed = True
    if failed:
        raise SourceError(BAD_RECORDING)
    return timing, crossings


def read_record(line: str, timing: Any, crossings: list[tuple[int, int, int, float]]) -> Any:
    """Read one line. Add the crossings of a TimingData change to `crossings`. Return the timing of a snapshot."""
    if len(line) > MAX_LINE_BYTES:
        raise SourceError(BAD_RECORDING)
    if not line.strip():
        return timing
    record = json.loads(line)
    if not isinstance(record, dict):
        return timing
    result = record.get("result")
    if record.get("type") == 3 and isinstance(result, dict):
        return result.get("TimingData")
    arguments = record.get("arguments")
    if record.get("type") != 1 or record.get("target") != "feed" or not isinstance(arguments, list):
        return timing
    if len(arguments) >= 3 and arguments[0] == "TimingData":
        moment = epoch(arguments[2])
        crossings.extend((driver, sector, segment, moment) for driver, sector, segment in crossings_of(arguments[1]))
    return timing


def read_location_folder(folder: Path) -> dict[int, list[tuple[float, float, float]]]:
    """Return the points of each driver from the files `*location_<driver>.json` of the folder."""
    # Not `Path.is_dir`: in Python 3.13 it raises OSError for a folder that the user cannot reach.
    files = sorted(folder.glob("*location_*.json")) if os.path.isdir(folder) else []
    if not 1 <= len(files) <= MAX_LOCATION_FILES:
        raise SourceError(BAD_LOCATION)
    tracks: dict[int, list[tuple[float, float, float]]] = {}
    for path in files:  # Bound: at most MAX_LOCATION_FILES files.
        suffix = path.stem.rsplit("_", 1)[1]
        if not (suffix.isascii() and suffix.isdecimal()):
            raise SourceError(BAD_LOCATION)
        tracks[int(suffix)] = read_points(path)
    return tracks


class Outline:
    """A closed polyline with the distance along the lap at each vertex (the spike code)."""

    def __init__(self, xy: list[tuple[float, float]]) -> None:
        self.xy = [*xy, xy[0]]
        self.cum = [0.0]
        for (x0, y0), (x1, y1) in pairwise(self.xy):
            self.cum.append(self.cum[-1] + math.hypot(x1 - x0, y1 - y0))
        self.length = self.cum[-1]

    def project(self, x: float, y: float) -> tuple[float, float]:
        """Return (distance along the lap, distance from the outline)."""
        best_off, best_s = math.inf, 0.0
        for i in range(len(self.xy) - 1):  # Bound: one pass over the segments.
            (x0, y0), (x1, y1) = self.xy[i], self.xy[i + 1]
            dx, dy = x1 - x0, y1 - y0
            seg2 = dx * dx + dy * dy
            u = 0.0 if seg2 == 0 else max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / seg2))
            off = math.hypot(x - (x0 + u * dx), y - (y0 + u * dy))
            if off < best_off:
                best_off, best_s = off, self.cum[i] + u * math.sqrt(seg2)
        return best_s, best_off


def position_at(track: list[tuple[float, float, float]], moment: float) -> tuple[float, float] | None:
    """Return the position at a moment by linear interpolation, or None when no two samples are close around it."""
    i = bisect.bisect_left(track, (moment,))
    if i == 0 or i >= len(track):
        return None
    (t0, x0, y0), (t1, x1, y1) = track[i - 1], track[i]
    if t1 - t0 > MAX_GAP_S:
        return None
    f = (moment - t0) / (t1 - t0) if t1 > t0 else 0.0
    return x0 + f * (x1 - x0), y0 + f * (y1 - y0)


def wrap(delta: float, length: float) -> float:
    return (delta + length / 2) % length - length / 2


def circular_median(values: list[float], length: float) -> float:
    ref = values[0]
    return (ref + statistics.median(wrap(v - ref, length) for v in values)) % length


def dedup(events: list[tuple[int, float]]) -> list[tuple[int, float]]:
    """Drop a repeat of one line within DEDUP_S. A dropped repeat renews the time of its line."""
    out: list[tuple[int, float]] = []
    last_seen: dict[int, float] = {}
    for line_id, moment in sorted(events, key=lambda event: event[1]):
        if moment - last_seen.get(line_id, -math.inf) > DEDUP_S:
            out.append((line_id, moment))
        last_seen[line_id] = moment
    return out


def sample_lines(
    outline: Outline,
    tracks: dict[int, list[tuple[float, float, float]]],
    events: dict[int, list[tuple[int, float]]],
    line_ids: list[int],
    scale: float,
) -> dict[int, list[float]]:
    """Return the lap distances (outline units) of the crossings of each line, from the location of each driver."""
    samples: dict[int, list[float]] = {k: [] for k in line_ids}
    for driver, driver_events in events.items():
        track = tracks.get(driver, [])
        for line_id, moment in driver_events:
            pos = position_at(track, moment)
            if pos is None:
                continue
            s, off = outline.project(*pos)
            if off * scale <= PIT_OFFSET_M:
                samples[line_id].append(s)
    return samples


def reference_times(events: dict[int, list[tuple[int, float]]], counted: list[int]) -> dict[int, float]:
    """Return the median time from the counted line before a line, for each line that has one."""
    order = {k: i for i, k in enumerate(counted)}
    durations: dict[int, list[float]] = {k: [] for k in counted}
    for driver_events in events.values():
        kept = [(k, t) for k, t in driver_events if k in order]
        for (k0, t0), (k1, t1) in pairwise(kept):
            if order[k1] == (order[k0] + 1) % len(counted) and 0 < t1 - t0 < MAX_DURATION_S:
                durations[k1].append(t1 - t0)
    return {k: statistics.median(v) for k, v in durations.items() if v}


def calibrate(
    outline: Outline,
    tracks: dict[int, list[tuple[float, float, float]]],
    events: dict[int, list[tuple[int, float]]],
    line_ids: list[int],
    scale: float,
) -> dict[str, Any]:
    """Return the place of each counted line (outline units), the reference times, the counted ids and the spread."""
    samples = sample_lines(outline, tracks, events, line_ids, scale)
    lines = {k: circular_median(v, outline.length) for k, v in samples.items() if len(v) >= MIN_LINE_SAMPLES}
    counted = [k for k in line_ids if k in lines]
    if len(counted) < 2:
        raise DataError(FEW_LINES)
    spread = [statistics.median(abs(wrap(s - lines[k], outline.length)) for s in samples[k]) * scale for k in counted]
    return {
        "lines": lines,
        "counted": counted,
        "reference": reference_times(events, counted),
        "spread_median_m": statistics.median(spread),
    }


def events_by_driver(
    crossings: list[tuple[int, int, int, float]], layout: tuple[int, ...]
) -> dict[int, list[tuple[int, float]]]:
    """Return the (line id, time) events of each driver. A crossing outside the layout is dropped."""
    offsets = tuple(accumulate(layout, initial=0))
    events: dict[int, list[tuple[int, float]]] = {}
    for driver, sector, segment, moment in crossings:
        if sector < len(layout) and segment < layout[sector]:
            events.setdefault(driver, []).append((offsets[sector] + segment, moment))
    return events


def derive(args: argparse.Namespace) -> tuple[dict[str, Any], str]:
    """Return the data object and the summary line. Raise SourceError or DataError."""
    timing, crossings = read_recording(args.recording)
    layout = layout_of(timing)
    if layout is None:
        raise DataError(NO_LAYOUT)
    events = {driver: dedup(found) for driver, found in events_by_driver(crossings, layout).items()}
    if not events:
        raise DataError(NO_CROSSING)
    outline_points = read_points(args.outline)
    if len(outline_points) < 3:
        raise DataError(NOT_A_TRACK)
    outline = Outline([(x, y) for _, x, y in outline_points])
    if not outline.length > 0:
        raise DataError(NOT_A_TRACK)
    scale = args.lap_m / outline.length
    stamps = [moment for *_, moment in crossings]
    window = (min(stamps), max(stamps) + CALIBRATION_TAIL_S)
    windowed = {d: [e for e in found if window[0] <= e[1] < window[1]] for d, found in events.items()}
    result = calibrate(outline, read_location_folder(args.location), windowed, list(range(sum(layout))), scale)
    data = {
        "schema": 1,
        "circuit_key": args.key,
        "lap_length_m": args.lap_m,
        "layout": list(layout),
        "outline": [[x, y] for _, x, y in outline_points],
        "lines": [
            {"id": k, "distance_m": result["lines"][k] * scale, "reference_s": result["reference"].get(k)}
            for k in result["counted"]
        ],
    }
    summary = (
        f"circuit={args.key} crossings={len(crossings)} drivers={len(events)} lines={len(result['counted'])} "
        f"references={len(result['reference'])} outline_points={len(outline_points)} "
        f"spread_median_m={result['spread_median_m']:.1f}"
    )
    return data, summary


def positive_lap(text: str) -> float:
    value = float(text)
    if not math.isfinite(value) or value <= 0:
        raise ValueError(text)
    return value


def circuit_key(text: str) -> int:
    value = int(text)
    if not 1 <= value <= MAX_CIRCUIT_KEY:
        raise ValueError(text)
    return value


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = OneLineParser(description="Derive the data file of one circuit.")
    parser.add_argument("--recording", type=Path, required=True)
    parser.add_argument("--location", type=Path, required=True)
    parser.add_argument("--outline", type=Path, required=True)
    parser.add_argument("--lap-m", type=positive_lap, required=True)
    parser.add_argument("--key", type=circuit_key, required=True)
    parser.add_argument("--out", type=Path, required=True)
    return parser.parse_args(argv)


def out_is_refused(args: argparse.Namespace) -> bool:
    """Return True when --out is a symlink (also a dangling one), no plain file, or an input (by path or hard link)."""
    out: Path = args.out
    # Not the `Path` questions: in Python 3.13 they raise OSError for a path that the user cannot reach.
    if not os.path.lexists(out):
        return False
    if os.path.islink(out) or not os.path.isfile(out):
        return True
    inputs = [args.recording, args.outline, *(sorted(args.location.glob("*")) if os.path.isdir(args.location) else [])]
    return any(os.path.exists(path) and out.samefile(path) for path in inputs)


def main(argv: list[str]) -> int:
    try:
        args = parse_args(argv)
    except (
        SystemExit
    ) as stop:  # argparse exits for a usage error (code 2, after one line on stderr) and for --help (code 0)
        return stop.code if isinstance(stop.code, int) else EXIT_USAGE
    if out_is_refused(args):
        print(f"{PREFIX}{BAD_OUT}", file=sys.stderr)
        return EXIT_USAGE
    try:
        data, summary = derive(args)
        parse_track(data)
    except SourceError as error:
        print(f"{PREFIX}{error}", file=sys.stderr)
        return EXIT_SOURCE
    except DataError as error:
        print(f"{PREFIX}{error}", file=sys.stderr)
        return EXIT_DATA
    except TrackDataError:
        print(f"{PREFIX}{NOT_A_TRACK}", file=sys.stderr)
        return EXIT_DATA
    try:
        replace_file(args.out, f"{json.dumps(data, indent=1)}\n".encode(), Path(__file__).stem)
    except OSError as error:
        print(f"{PREFIX}{BAD_WRITE}: {error.strerror}", file=sys.stderr)
        return EXIT_USAGE
    print(summary)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
