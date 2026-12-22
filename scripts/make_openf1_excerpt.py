#!/usr/bin/env python3
"""Build the tracked Montreal replay recording from a full OpenF1 capture (SPEC-08 D2).

The script reads a full capture folder and writes the small excerpt folder that the
replay tests use. The output is deterministic: the same capture gives the same bytes.
"""

import argparse
import json
import os
import stat
import sys
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

DEFAULT_SOURCE = Path("data/fixtures/1285_11291")
DEFAULT_DEST = Path("src/pitwall/demo_data/1285_11291_excerpt")

EXIT_OK = 0
EXIT_SOURCE = 3
EXIT_COUNTS = 4
EXIT_SIZE = 5
EXIT_OUTPUT = 6

PREFIX = "make_openf1_excerpt: "

# Fixed texts of the guards. A name in a raise call keeps the text out of the message rules.
MSG_TIMESTAMP = "Timestamp must be string or None"
MSG_RECORDS_LIST = "records must be a list"
MSG_DATE_KEY = "date_key must be a string"
MSG_TOO_MANY_FILTER = "Too many records to filter"
MSG_TOO_MANY_SEED = "Too many records to seed"
MSG_RAW_LIST = "raw_location_all must be a list"
MSG_TOO_MANY_RAW = "Too many records in raw_location_all"
MSG_PATH_TYPE = "Path must be a Path object"
MSG_NOT_OBJECTS = "expected a list of JSON objects"

# INVARIANT: Window bounds are fixed to Montreal mid-race window (lap 16-17).
# Invariant: WL1_STR is the location window upper bound, extending the replay window to capture the full circuit.
W0_STR = "2026-05-24T20:30:00+00:00"
W1_STR = "2026-05-24T20:31:00+00:00"
WL1_STR = "2026-05-24T20:32:30+00:00"
W0 = datetime.fromisoformat(W0_STR)
W1 = datetime.fromisoformat(W1_STR)
WL1 = datetime.fromisoformat(WL1_STR)

# ASSUMPTION: Target counts from AC-3 and SPEC-09 specifications must match filtered results exactly.
# Invariant: Each stream must have exactly the target number of records in the final excerpt.
TARGET_COUNTS = {
    "drivers.json": 22,
    "stints.json": 56,
    "laps.json": 38,
    "position.json": 30,
    "intervals.json": 272,
    "pit.json": 2,
    "race_control.json": 3,
    "location.json": 567,
    "location_all.json": 3300,
}

# The excerpt is tracked in git, so it must stay small.
# The replay test tests/test_replay.py guards the same limit.
MAX_DIR_BYTES = 700000

# The cause of an error in a stderr line stays short. A bad value in the data can be very long.
MAX_CAUSE_CHARS = 200

# Streams that are cut to the replay window: (file, date key, add a seed record).
WINDOW_STREAMS = [
    ("laps.json", "date_start", True),
    ("position.json", "date", True),
    ("intervals.json", "date", False),
    ("pit.json", "date", False),
    ("race_control.json", "date", False),
]


class ExcerptError(ValueError):
    """An expected failure of the script. Each kind has its own exit code."""

    exit_code = 1


class SourceError(ExcerptError):
    """The source folder or one of its files cannot be read."""

    exit_code = EXIT_SOURCE


class CountsError(ExcerptError):
    """A stream does not have its target number of records."""

    exit_code = EXIT_COUNTS


class SizeError(ExcerptError):
    """The excerpt folder is too big."""

    exit_code = EXIT_SIZE


class OutputError(ExcerptError):
    """The output folder or one of its files cannot be read or written."""

    exit_code = EXIT_OUTPUT


def parse_timestamp(val: str | None) -> datetime | None:
    """Parses timestamp with offset, assuming UTC if timezone info is missing.

    Assumptions: Timestamps are ISO-8601 strings or None.
    """
    if val is not None and not isinstance(val, str):
        raise TypeError(MSG_TIMESTAMP)
    if not val:
        return None
    dt = datetime.fromisoformat(val)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def check_stream_args(records: list[dict], date_key: str, too_many: str) -> None:
    """Guards the arguments of a stream filter. The text of the last guard comes from the caller."""
    if not isinstance(records, list):
        raise TypeError(MSG_RECORDS_LIST)
    if not isinstance(date_key, str):
        raise TypeError(MSG_DATE_KEY)
    if len(records) >= 100000:
        raise ValueError(too_many)


def filter_stream_by_window(records: list[dict], date_key: str, w0: datetime, w1: datetime) -> list[dict]:
    """Filters records strictly inside the window w0 <= ts < w1.

    Loop Bound: Bounded by length of records, which is less than 100000.
    """
    check_stream_args(records, date_key, MSG_TOO_MANY_FILTER)
    filtered = []
    for r in records:
        ts_val = r.get(date_key)
        if ts_val is not None:
            dt = parse_timestamp(ts_val)
            if dt and w0 <= dt < w1:
                filtered.append(r)
    return filtered


def find_seeds(records: list[dict], date_key: str, w0: datetime) -> dict[int, dict]:
    """Finds the latest record strictly before w0 for each driver.

    Loop Bound: Bounded by length of records, which is less than 100000.
    """
    seeds = {}
    for r in records:
        drv = r.get("driver_number")
        if drv is None:
            continue
        ts_val = r.get(date_key)
        if ts_val is None:
            continue
        dt = parse_timestamp(ts_val)
        if dt and dt < w0:
            # INVARIANT: If timestamps are identical, the last record in source array order takes precedence.
            current_seed = seeds.get(drv)
            if current_seed is None:
                seeds[drv] = r
            else:
                curr_dt = parse_timestamp(current_seed.get(date_key))
                if curr_dt and curr_dt <= dt:
                    seeds[drv] = r
    return seeds


def get_seeded_records(records: list[dict], date_key: str, w0: datetime, w1: datetime) -> list[dict]:
    """Filters by window and adds the latest seed record strictly before w0 per driver.

    Loop Bound: Bounded by length of records, which is less than 100000.
    """
    check_stream_args(records, date_key, MSG_TOO_MANY_SEED)
    window_records = filter_stream_by_window(records, date_key, w0, w1)
    seeds = find_seeds(records, date_key, w0)

    seed_ids = {id(r) for r in seeds.values()}
    window_ids = {id(r) for r in window_records}
    return [r for r in records if id(r) in seed_ids or id(r) in window_ids]


def cause_text(exc: Exception) -> str:
    """The text of an error on one line, with no unprintable character, cut to MAX_CAUSE_CHARS."""
    shown = "".join(char if char.isprintable() else " " for char in str(exc))
    return " ".join(shown.split())[:MAX_CAUSE_CHARS]


def read_stat(path: Path, error: type[ExcerptError], *, follow: bool = True) -> os.stat_result | None:
    """The state of a path, or None if nothing is at the path.

    This is the one place that reads the state of a path. On a parent folder without search permission,
    Path.is_file, Path.is_dir and Path.exists raise in Python 3.13, and they give False from Python 3.14 on.
    Each other failure becomes the given error.
    """
    try:
        return path.stat(follow_symlinks=follow)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as exc:
        raise error(f"cannot read {path}: {cause_text(exc)}") from exc  # noqa: TRY003 - the exit line names the path and the cause


def load_json(path: Path) -> list[dict]:
    """Reads one JSON file of the capture. It must be a regular file that holds a list of objects."""
    state = read_stat(path, SourceError)
    if state is None or not stat.S_ISREG(state.st_mode):
        raise SourceError(f"cannot read {path}: it is missing or is not a regular file")  # noqa: TRY003 - the exit line names the file
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, RecursionError) as exc:
        raise SourceError(f"cannot read {path}: {cause_text(exc)}") from exc  # noqa: TRY003 - the exit line names the file and the cause
    if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
        raise SourceError(f"cannot read {path}: {MSG_NOT_OBJECTS}")  # noqa: TRY003 - the exit line names the file
    return data


def select_stream(name: str, select: Callable[..., list[dict]], *args: object) -> list[dict]:
    """Runs one selection. A bad value in the data becomes a SourceError that names the file.

    The error classes of this script pass through. Other errors keep their traceback.
    """
    try:
        return select(*args)
    except ExcerptError:
        raise
    except (TypeError, ValueError) as exc:
        raise SourceError(f"cannot use {name}: {cause_text(exc)}") from exc  # noqa: TRY003 - the exit line names the file and the cause


def select_driver_location(records: list[dict]) -> list[dict]:
    """Gives the seed and the 1 Hz window records of one driver, in date order.

    Loop Bound: Bounded by the records of one driver, which is less than 200,000.
    Invariant: seed date < W0; window record date W0 <= date < WL1.
    """
    ordered = sorted(records, key=lambda x: parse_timestamp(x.get("date")))  # ty: ignore[no-matching-overload] - a missing date among dates fails here and becomes a SourceError
    seed = None
    window_records = []
    seen_floored_seconds = set()
    for r in ordered:
        dt = parse_timestamp(r.get("date"))
        if dt and dt < W0:
            seed = r
        elif dt and dt < WL1:
            floored_dt = dt.replace(microsecond=0)
            if floored_dt not in seen_floored_seconds:
                seen_floored_seconds.add(floored_dt)
                window_records.append(r)
    return ([seed] if seed else []) + window_records


def select_location_all(raw_location_all: list[dict]) -> list[dict]:
    """Downsamples the multi-driver location feed to 1 Hz per driver, with one seed each.

    The result is sorted by (date, driver_number) so that the bytes are stable.
    Failure Mode: raises TypeError if the feed is not a list, or ValueError if it has 200,000 records or more.
    """
    if not isinstance(raw_location_all, list):
        raise TypeError(MSG_RAW_LIST)
    if len(raw_location_all) >= 200000:
        raise ValueError(MSG_TOO_MANY_RAW)

    by_driver: dict[int, list[dict]] = {}
    for r in raw_location_all:
        drv = r.get("driver_number")
        if drv is not None:
            by_driver.setdefault(drv, []).append(r)

    selected = []
    for records in by_driver.values():
        selected.extend(select_driver_location(records))
    selected.sort(key=lambda r: (parse_timestamp(r.get("date")), r.get("driver_number")))
    return selected


def build_manifest(counts: dict[str, int]) -> dict:
    """Describes the excerpt: where it came from, its windows and its record counts."""
    return {
        "generated_by": "scripts/make_openf1_excerpt.py",
        "source": "Montreal Race 2026-05-24",
        "meeting_key": 1285,
        "session_key": 11291,
        "circuit_short_name": "Montreal",
        "seeded_streams": ["laps", "location", "position"],
        "record_counts": {
            "drivers": counts["drivers.json"],
            "stints": counts["stints.json"],
            "laps": counts["laps.json"],
            "location": counts["location.json"],
            "location_all": counts["location_all.json"],
            "position": counts["position.json"],
            "intervals": counts["intervals.json"],
            "pit": counts["pit.json"],
            "race_control": counts["race_control.json"],
        },
        "replay_window": {"start": W0_STR, "end": W1_STR},
        "location_window": {"start": W0_STR, "end": WL1_STR},
    }


def check_source(src_dir: Path) -> None:
    """Raises SourceError if the source folder does not exist."""
    state = read_stat(src_dir, SourceError)
    if state is None or not stat.S_ISDIR(state.st_mode):
        raise SourceError(f"source folder not found: {src_dir}")  # noqa: TRY003 - the exit line names the folder


def make_folder(path: Path) -> None:
    """Makes a folder and its parents. A failure is an OutputError."""
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise OutputError(f"cannot create {path}: {cause_text(exc)}") from exc  # noqa: TRY003 - the exit line names the folder and the cause


def process_excerpt(src_dir: Path, dest_dir: Path) -> dict[str, int]:
    """Reads full capture files, applies filtering rules, and writes excerpt files into dest_dir.

    Loop Bound: Fixed iteration over the 5 filtered streams.
    """
    check_source(src_dir)
    make_folder(dest_dir)

    counts = {}
    for filename in ("drivers.json", "stints.json"):
        records = load_json(src_dir / filename)
        counts[filename] = len(records)
        write_serialized(dest_dir / filename, records)

    for filename, date_key, seed_stream in WINDOW_STREAMS:
        records = load_json(src_dir / filename)
        select = get_seeded_records if seed_stream else filter_stream_by_window
        filtered = select_stream(filename, select, records, date_key, W0, W1)
        counts[filename] = len(filtered)
        write_serialized(dest_dir / filename, filtered)

    # The source file name has a driver suffix. The excerpt file name has none.
    # The location window ends at WL1 (20:32:30), not at W1 (20:31:00).
    raw_location = load_json(src_dir / "location_driver1.json")
    location = select_stream("location_driver1.json", get_seeded_records, raw_location, "date", W0, WL1)
    counts["location.json"] = len(location)
    write_serialized(dest_dir / "location.json", location)

    raw_all = load_json(src_dir / "location_all_raw.json")
    location_all = select_stream("location_all_raw.json", select_location_all, raw_all)
    counts["location_all.json"] = len(location_all)
    write_serialized(dest_dir / "location_all.json", location_all)

    write_serialized(dest_dir / "manifest.json", build_manifest(counts))
    return counts


def write_serialized(path: Path, obj: object) -> None:
    """Writes JSON object with sorted keys, no whitespace separators, and a trailing newline.

    INVARIANT: Trailing newline prevents pre-commit hooks from modifying
    serialized files.
    Failure Modes: raises SourceError if a record is nested too deep to write, because from Python 3.14 on
    json.load accepts more levels than json.dumps. Raises OutputError if the file cannot be written.
    """
    if not isinstance(path, Path):
        raise TypeError(MSG_PATH_TYPE)
    try:
        content = json.dumps(obj, sort_keys=True, separators=(",", ":")) + "\n"
    except RecursionError as exc:
        raise SourceError(f"cannot use the records of {path.name}: {cause_text(exc)}") from exc  # noqa: TRY003 - the exit line names the file and the cause
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
    except OSError as exc:
        raise OutputError(f"cannot write {path}: {cause_text(exc)}") from exc  # noqa: TRY003 - the exit line names the file and the cause


def check_counts(counts: dict[str, int], verbose: bool) -> None:
    """Checks each stream against its target. Raises CountsError if any differs.

    With verbose, it prints one line for each stream.
    """
    misses = []
    for filename, target in TARGET_COUNTS.items():
        actual = counts.get(filename, 0)
        if verbose:
            print(f"{filename}: target {target}, actual {actual}")
        if actual != target:
            misses.append(f"{filename} (target {target}, actual {actual})")
    if misses:
        raise CountsError("counts differ from the targets: " + ", ".join(misses))


def folder_bytes(folder: Path, skip: set[str]) -> int:
    """The bytes of the regular files in folder whose names are not in skip.

    A folder that does not exist holds 0 bytes. A link, a folder and each other kind of entry do not count.
    A folder that cannot be listed is an error, and it is never counted as empty.
    """
    try:
        names = os.listdir(folder)
    except (FileNotFoundError, NotADirectoryError):
        return 0
    except OSError as exc:
        raise OutputError(f"cannot read {folder}: {cause_text(exc)}") from exc  # noqa: TRY003 - the exit line names the folder and the cause
    total = 0
    for name in names:
        state = None if name in skip else read_stat(folder / name, OutputError, follow=False)
        if state is not None and stat.S_ISREG(state.st_mode):
            total += state.st_size
    return total


def check_size(build_dir: Path, dest_dir: Path, verbose: bool) -> None:
    """Checks the size that dest_dir will hold after the install. Raises SizeError if it is not under the limit.

    The size is the built files plus the regular files of dest_dir that the install does not replace.
    It counts each regular file of the folder and no link. The replay test in tests/test_replay.py
    counts only the *.json files of the tracked folder and follows links.
    With verbose, it prints the size.
    """
    built_names = {p.name for p in build_dir.glob("*")}
    total_bytes = folder_bytes(build_dir, set()) + folder_bytes(dest_dir, built_names)
    if verbose:
        print(f"Total directory size: {total_bytes} bytes")
    if total_bytes >= MAX_DIR_BYTES:
        raise SizeError(f"size {total_bytes} bytes is not under the limit of {MAX_DIR_BYTES} bytes")  # noqa: TRY003 - the exit line names the size


def make_build_dir(parent: Path | None) -> tempfile.TemporaryDirectory[str]:
    """Makes a build folder in parent, or in the system temporary folder if parent is None.

    A failure is an OutputError.
    """
    try:
        return tempfile.TemporaryDirectory(dir=parent, prefix=".excerpt-build-")
    except OSError as exc:
        where = parent or tempfile.gettempdir()
        raise OutputError(f"cannot create a build folder in {where}: {cause_text(exc)}") from exc  # noqa: TRY003 - the exit line names the folder and the cause


def install_files(build_dir: Path, dest_dir: Path) -> None:
    """Moves each built file into the output folder. A link at an output name is replaced.

    No file moves if an output name is a folder, so that refusal leaves the output folder as it was.
    A failure in the middle of the moves has no rollback. The files that moved before it stay new
    and the others stay old.
    """
    make_folder(dest_dir)
    names = sorted(p.name for p in build_dir.iterdir())
    for name in names:
        target = dest_dir / name
        state = read_stat(target, OutputError, follow=False)
        if state is not None and stat.S_ISDIR(state.st_mode):
            raise OutputError(f"output name is a folder, not a file: {target}")  # noqa: TRY003 - the exit line names the path
    for name in names:
        try:
            os.replace(build_dir / name, dest_dir / name)
        except OSError as exc:
            raise OutputError(f"cannot write {dest_dir / name}: {cause_text(exc)}") from exc  # noqa: TRY003 - the exit line names the file and the cause


def build_and_check(src_dir: Path, build_dir: Path, dest_dir: Path, verbose: bool) -> None:
    """Builds the excerpt in build_dir and checks the counts and the size that dest_dir will hold."""
    counts = process_excerpt(src_dir, build_dir)
    check_counts(counts, verbose)
    check_size(build_dir, dest_dir, verbose)


def publish_excerpt(src_dir: Path, dest_dir: Path, *, dry_run: bool = False, verbose: bool = False) -> None:
    """Builds the excerpt in a build folder, checks it, and only then moves it into dest_dir.

    The build folder is beside dest_dir. In a dry run it is in the system temporary folder,
    and nothing is written at dest_dir or beside it. A real run makes the parent folders of
    dest_dir before the build. They stay if a later step fails.
    """
    check_source(src_dir)
    dest_state = read_stat(dest_dir, OutputError)
    if dest_state is not None and stat.S_ISREG(dest_state.st_mode):
        raise OutputError(f"output path is a file, not a folder: {dest_dir}")  # noqa: TRY003 - the exit line names the path
    if dry_run:
        with make_build_dir(None) as build:
            build_and_check(src_dir, Path(build), dest_dir, verbose)
        return
    make_folder(dest_dir.parent)
    with make_build_dir(dest_dir.parent) as build:
        build_and_check(src_dir, Path(build), dest_dir, verbose)
        install_files(Path(build), dest_dir)


def same_folder(first: Path, second: Path) -> bool:
    """True if both paths name one folder. A volume that ignores case can give two spellings of one folder.

    The first path is the source folder and the second is the output folder. Two folders that exist
    are compared by identity. A path that does not exist is compared after resolve.
    """
    first_state = read_stat(first, SourceError)
    second_state = read_stat(second, OutputError)
    if first_state is not None and second_state is not None:
        return os.path.samestat(first_state, second_state)
    return first.resolve() == second.resolve()


def build_parser() -> argparse.ArgumentParser:
    """The command line: two optional folders and a list of exit codes."""
    parser = argparse.ArgumentParser(
        description="Build the tracked replay excerpt from a full OpenF1 capture.",
        epilog=(
            "exit codes: "
            f"{EXIT_OK} success; "
            "1 internal error; "
            "2 usage error; "
            f"{EXIT_SOURCE} source folder or one of its files cannot be read; "
            f"{EXIT_COUNTS} a stream count differs from its target; "
            f"{EXIT_SIZE} excerpt size is not under {MAX_DIR_BYTES} bytes; "
            f"{EXIT_OUTPUT} output folder cannot be read or written. "
            "On failure one line goes to stderr. On success nothing is printed unless --verbose is set."
        ),
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=DEFAULT_SOURCE,
        help=f"folder with the full capture (default: {DEFAULT_SOURCE})",
    )
    parser.add_argument(
        "--dest",
        type=Path,
        default=DEFAULT_DEST,
        help=f"folder for the excerpt (default: {DEFAULT_DEST})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="build and check the excerpt and write nothing at --dest or beside it",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="print the count of each stream and the size to stdout (default: print nothing on success)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Runs the script and gives the exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        # The same folder would replace the capture with its own excerpt, and git cannot restore it.
        if same_folder(args.source, args.dest):
            parser.error("--source and --dest must be different folders")
        publish_excerpt(args.source, args.dest, dry_run=args.dry_run, verbose=args.verbose)
    except ExcerptError as exc:
        print(f"{PREFIX}{exc}", file=sys.stderr)
        return exc.exit_code
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
