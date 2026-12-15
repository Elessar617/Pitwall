"""The status and uninstall commands of the feed recorder scheduler, through main with a fake launchd."""

import json
import os
import plistlib
import signal
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import schedule_feed_recorder as sched
from schedule_feed_fakes import (  # noqa: F401 - pytest finds the fixture by name
    UID,
    BrokenStdout,
    World,
    at,
    make_race,
    no_real_world,
)

pytestmark = pytest.mark.usefixtures("no_real_world")

PREFIX = "dev.pitwall.feed-recorder."
RACE = f"{PREFIX}2026-23-race"
QUALIFYING = f"{PREFIX}2026-23-qualifying"
STATUS_KEYS = ["label", "loaded", "fires_local", "ends_utc", "out_dir", "runnable", "expired"]


def weekend_world(tmp_path: Path) -> World:
    """A world with the race and the qualifying jobs installed."""
    world = World(tmp_path, [make_race(qualifying=at(5, 14), start=at(6, 13))])
    assert world.main("install") == 0
    world.launchctl.calls.clear()
    return world


def rows(capsys: pytest.CaptureFixture[str]) -> list[dict[str, object]]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def error_line(text: str) -> str:
    return f"schedule_feed_recorder: {text}\n"


def rewrite_plist(world: World, label: str, change) -> None:
    path = world.agents / f"{label}.plist"
    plist = plistlib.loads(path.read_bytes())
    change(plist)
    path.write_bytes(plistlib.dumps(plist))


def test_status_lists_each_job_with_its_state_and_times(tmp_path, capsys):
    world = weekend_world(tmp_path)
    capsys.readouterr()
    del world.launchctl.states[QUALIFYING]

    code = world.main("status")

    shown = rows(capsys)
    assert code == 0
    assert shown[1] == {
        "label": RACE,
        "loaded": True,
        "fires_local": "12-06 16:40",
        "ends_utc": "2026-12-06T16:30:00Z",
        "out_dir": f"{world.repo}/data/live-validation/feed/2026-12-06-race",
        "runnable": True,
        "expired": False,
    }
    assert [(row["label"], row["loaded"]) for row in shown] == [(QUALIFYING, False), (RACE, True)]
    assert all(list(row) == STATUS_KEYS for row in shown)


@pytest.mark.parametrize(
    ("now", "expired"),
    [(at(6, 16, 29, 59), False), (at(6, 16, 30), True), (at(6, 16, 30, 1), True)],
    ids=["1-s-before", "at-end", "1-s-after"],
)
def test_status_marks_an_expired_job_at_its_end_time(tmp_path, capsys, now, expired):
    world = weekend_world(tmp_path)
    capsys.readouterr()
    world.now = now

    code = world.main("status")

    race_row = rows(capsys)[1]
    assert code == 0
    assert race_row["expired"] is expired


@pytest.mark.parametrize("gone", ["python", "script"])
def test_status_says_a_job_is_not_runnable_when_its_python_or_script_is_gone(tmp_path, capsys, gone):
    world = weekend_world(tmp_path)
    capsys.readouterr()
    (world.repo / (".venv/bin/python" if gone == "python" else "scripts/record_feed.py")).unlink()

    code = world.main("status")

    assert code == 0
    assert [row["runnable"] for row in rows(capsys)] == [False, False]


def break_python_folder(world: World) -> None:
    python = world.repo / ".venv" / "bin" / "python"
    python.unlink()
    python.mkdir()


def break_python_mode(world: World) -> None:
    (world.repo / ".venv" / "bin" / "python").chmod(0o644)


def break_recorder_folder(world: World) -> None:
    recorder = world.repo / "scripts" / "record_feed.py"
    recorder.unlink()
    recorder.mkdir()


# One fact that launchd cannot start the job for each id, and `status` still exits 0 for `runnable` false.
UNSTARTABLE = {
    "python-is-a-folder": break_python_folder,
    "python-has-no-execute-bit": break_python_mode,
    "recorder-is-a-folder": break_recorder_folder,
}


@pytest.mark.parametrize("breaker", UNSTARTABLE.values(), ids=UNSTARTABLE.keys())
def test_status_marks_a_job_not_runnable_when_launchd_cannot_start_its_program(tmp_path, capsys, breaker):
    world = weekend_world(tmp_path)
    capsys.readouterr()
    breaker(world)

    code = world.main("status")

    assert code == 0
    assert [row["runnable"] for row in rows(capsys)] == [False, False]


def test_status_ignores_other_launch_agents_and_prints_nothing_with_no_job(tmp_path, capsys):
    world = World(tmp_path)
    world.agents.mkdir()
    for name in ("com.example.other", "dev.pitwall.live-probe.7", f"{PREFIX}BAD", f"{PREFIX}2026-1-Race"):
        (world.agents / f"{name}.plist").write_bytes(plistlib.dumps({"Label": name}))

    code = world.main("status")

    captured = capsys.readouterr()
    assert (code, captured.out, captured.err) == (0, "", "")
    assert world.launchctl.calls == []


def break_garbage(world: World, label: str) -> None:
    (world.agents / f"{label}.plist").write_bytes(b"this is not a property list")


def break_missing_key(world: World, label: str) -> None:
    rewrite_plist(world, label, lambda plist: plist.pop("StartCalendarInterval"))


def break_short_program(world: World, label: str) -> None:
    rewrite_plist(world, label, lambda plist: plist.update(ProgramArguments=plist["ProgramArguments"][:6]))


def break_end_text(world: World, label: str) -> None:
    def change(plist: dict) -> None:
        plist["ProgramArguments"][6] = "tomorrow"

    rewrite_plist(world, label, change)


def break_program_type(world: World, label: str) -> None:
    rewrite_plist(world, label, lambda plist: plist.update(ProgramArguments="not a list of arguments"))


def break_out_dir_type(world: World, label: str) -> None:
    def change(plist: dict) -> None:
        plist["ProgramArguments"][5] = b"/not/text"

    rewrite_plist(world, label, change)


def break_minute_type(world: World, label: str) -> None:
    rewrite_plist(world, label, lambda plist: plist["StartCalendarInterval"].update(Minute=True))


def binary_plist_of_nested_arrays(depth: int) -> bytes:
    """A binary property list of `depth` arrays, each holding the next. `plistlib.dumps` cannot write it."""
    ref_size = 2  # The depth is below 65536, so two bytes hold an object number and an offset.
    body = b"bplist00"
    offsets = []
    for number in range(1, depth):
        offsets.append(len(body))
        body += bytes([0xA1]) + number.to_bytes(ref_size, "big")
    offsets.append(len(body))
    body += bytes([0xA0])
    table = b"".join(offset.to_bytes(ref_size, "big") for offset in offsets)
    trailer = (
        bytes(6) + bytes([ref_size, ref_size]) + depth.to_bytes(8, "big") + bytes(8) + len(body).to_bytes(8, "big")
    )
    return body + table + trailer


def break_deep_nesting(world: World, label: str) -> None:
    (world.agents / f"{label}.plist").write_bytes(binary_plist_of_nested_arrays(5000))


def break_field(field: str, value: object) -> Callable[[World, str], None]:
    """A breaker that puts a bad value in one time field of the job file."""

    def breaker(world: World, label: str) -> None:
        rewrite_plist(world, label, lambda plist: plist["StartCalendarInterval"].update({field: value}))

    return breaker


# One id for each bad time field: a bool is an int in Python, and each field has a range that launchd also holds.
BAD_FIELDS = {
    "month-is-a-bool": ("Month", True),
    "day-is-a-bool": ("Day", True),
    "hour-is-a-bool": ("Hour", True),
    "month-below-range": ("Month", 0),
    "day-below-range": ("Day", 0),
    "hour-below-range": ("Hour", -1),
    "minute-below-range": ("Minute", -1),
    "month-above-range": ("Month", 13),
    "day-above-range": ("Day", 32),
    "hour-above-range": ("Hour", 24),
    "minute-above-range": ("Minute", 60),
}


BREAKERS = {
    "garbage": break_garbage,
    "missing-key": break_missing_key,
    "short-program": break_short_program,
    "bad-end-text": break_end_text,
    "program-not-a-list": break_program_type,
    "out-dir-not-text": break_out_dir_type,
    "minute-is-a-bool": break_minute_type,
    "deep-binary-nesting": break_deep_nesting,
    **{name: break_field(*bad) for name, bad in BAD_FIELDS.items()},
}


@pytest.mark.parametrize("breaker", BREAKERS.values(), ids=BREAKERS.keys())
def test_status_marks_an_unreadable_property_list_and_lists_the_others(tmp_path, capsys, breaker):
    world = weekend_world(tmp_path)
    capsys.readouterr()
    breaker(world, RACE)

    code = world.main("status")

    shown = rows(capsys)
    assert code == 1
    assert shown[1] == {"label": RACE, "error": "unreadable property list"}
    assert shown[0]["label"] == QUALIFYING
    assert list(shown[0]) == STATUS_KEYS


# The two edges of every time range, in one job file each. `fires_local` is the text that `status` builds from them.
EDGES = {
    "all-low-edges": ({"Month": 1, "Day": 1, "Hour": 0, "Minute": 0}, "01-01 00:00"),
    "all-high-edges": ({"Month": 12, "Day": 31, "Hour": 23, "Minute": 59}, "12-31 23:59"),
}


@pytest.mark.parametrize(("fields", "fires_local"), EDGES.values(), ids=EDGES.keys())
def test_status_reads_the_edge_values_of_each_time_field(tmp_path, capsys, fields, fires_local):
    world = weekend_world(tmp_path)
    capsys.readouterr()
    rewrite_plist(world, RACE, lambda plist: plist["StartCalendarInterval"].update(fields))

    code = world.main("status")

    shown = rows(capsys)
    assert code == 0
    assert list(shown[1]) == STATUS_KEYS
    assert shown[1]["label"] == RACE
    assert shown[1]["fires_local"] == fires_local


FIFO_WAIT_LIMIT_S = 5  # The timer stops a status run that waits on a FIFO. A run with no wait ends in far less time.


def test_status_does_not_wait_on_a_job_file_that_is_a_fifo(tmp_path, capsys):
    world = weekend_world(tmp_path)
    capsys.readouterr()
    fifo = world.agents / f"{RACE}.plist"
    fifo.unlink()
    os.mkfifo(fifo)

    def on_timer(signum, frame):
        # pytest.fail raises a BaseException, so the command runner does not catch it.
        pytest.fail("status waited on a FIFO")

    old_handler = signal.signal(signal.SIGALRM, on_timer)
    signal.alarm(FIFO_WAIT_LIMIT_S)
    try:
        code = world.main("status")
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old_handler)

    shown = rows(capsys)
    assert code == 1
    assert shown[1] == {"label": RACE, "error": "unreadable property list"}
    assert shown[0]["label"] == QUALIFYING
    assert list(shown[0]) == STATUS_KEYS


def test_status_gives_an_error_row_for_a_fifo_that_holds_a_whole_job_file(tmp_path, capsys):
    world = weekend_world(tmp_path)
    capsys.readouterr()
    fifo = world.agents / f"{RACE}.plist"
    whole_job_file = fifo.read_bytes()
    fifo.unlink()
    os.mkfifo(fifo)
    # An O_RDWR descriptor that does not wait holds the FIFO open, so the bytes stay in the pipe for the reader.
    held = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
    try:
        os.write(held, whole_job_file)
        code = world.main("status")
    finally:
        os.close(held)

    shown = rows(capsys)
    assert code == 1
    assert shown[1] == {"label": RACE, "error": "unreadable property list"}
    assert shown[0]["label"] == QUALIFYING
    assert list(shown[0]) == STATUS_KEYS


@pytest.mark.parametrize("failure", ["error", "KeyboardInterrupt"])
def test_status_marks_a_job_whose_launchd_state_cannot_be_read(tmp_path, capsys, failure):
    world = weekend_world(tmp_path)
    capsys.readouterr()
    if failure == "error":
        world.launchctl.refuse_print_of[RACE] = (5, "Operation not permitted")
        code = world.main("status")
        shown = rows(capsys)
        assert code == 1
        assert shown[1] == {
            "label": RACE,
            "error": f"cannot read the state of {RACE} from launchd (5): Operation not permitted",
        }
        assert shown[0]["label"] == QUALIFYING
    else:
        world.launchctl.raises["print"] = KeyboardInterrupt()
        with pytest.raises(KeyboardInterrupt):
            world.main("status")


def test_the_list_of_installed_jobs_stops_at_the_cap(tmp_path, capsys):
    world = weekend_world(tmp_path)
    capsys.readouterr()
    payload = (world.agents / f"{RACE}.plist").read_bytes()
    for number in range(sched.MAX_LISTED_JOBS + 1):
        (world.agents / f"{PREFIX}{1000 + number}-1-race.plist").write_bytes(payload)

    code = world.main("status")

    captured = capsys.readouterr()
    assert len(captured.out.splitlines()) == sched.MAX_LISTED_JOBS
    assert captured.err == error_line("more than 200 jobs are installed, the list holds the first 200")
    assert code == 1


def test_uninstall_removes_every_feed_recorder_job_and_leaves_other_agents(tmp_path, capsys):
    world = weekend_world(tmp_path)
    capsys.readouterr()
    other = world.agents / "com.example.other.plist"
    other.write_bytes(plistlib.dumps({"Label": "com.example.other"}))

    code = world.main("uninstall")

    assert code == 0
    assert rows(capsys) == [{"action": "removed", "label": QUALIFYING}, {"action": "removed", "label": RACE}]
    assert world.plist_files() == [other]
    assert world.launchctl.states == {}


def test_uninstall_unloads_the_job_before_it_deletes_the_file(tmp_path, capsys):
    world = weekend_world(tmp_path)
    capsys.readouterr()
    world.launchctl.stuck.add(RACE)

    code = world.main("uninstall", RACE)

    assert code == 1
    assert capsys.readouterr().err == error_line(f"{RACE}: launchd still holds {RACE} after the bootout")
    assert (world.agents / f"{RACE}.plist").exists()


def make_launchd_fail(world: World) -> type[BaseException] | None:
    world.launchctl.refuse_print_of[QUALIFYING] = (5, "Operation not permitted")
    return None


def make_unlink_fail(world: World) -> type[BaseException] | None:
    path = world.agents / f"{QUALIFYING}.plist"
    path.unlink()
    path.mkdir()
    return None


def make_launchd_interrupt(world: World) -> type[BaseException] | None:
    world.launchctl.raises["bootout"] = KeyboardInterrupt()
    return KeyboardInterrupt


FAILURES = {"LaunchdError": make_launchd_fail, "OSError": make_unlink_fail, "KeyboardInterrupt": make_launchd_interrupt}


@pytest.mark.parametrize("failure", FAILURES.values(), ids=FAILURES.keys())
def test_uninstall_goes_on_past_a_failed_label_and_exits_1(tmp_path, capsys, failure):
    world = weekend_world(tmp_path)
    capsys.readouterr()
    reaches_caller = failure(world)

    if reaches_caller is not None:
        with pytest.raises(reaches_caller):
            world.main("uninstall")
        return
    code = world.main("uninstall")

    captured = capsys.readouterr()
    assert code == 1
    assert rows_of(captured.out) == [{"action": "removed", "label": RACE}]
    assert captured.err.startswith(f"schedule_feed_recorder: {QUALIFYING}: ")
    assert not (world.agents / f"{RACE}.plist").exists()


def rows_of(text: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in text.splitlines()]


def test_uninstall_reports_removed_absent_and_would_remove(tmp_path, capsys):
    world = World(tmp_path)
    world.agents.mkdir()
    file_only = f"{PREFIX}2026-1-race"
    (world.agents / f"{file_only}.plist").write_bytes(b"x")
    nothing = f"{PREFIX}2026-2-race"

    removed = world.main("uninstall", file_only)
    absent = world.main("uninstall", nothing)
    (world.agents / f"{file_only}.plist").write_bytes(b"x")
    calls_before = list(world.launchctl.calls)
    would = world.main("uninstall", file_only, "--dry-run")

    assert (removed, absent, would) == (0, 0, 0)
    assert rows(capsys) == [
        {"action": "removed", "label": file_only},
        {"action": "absent", "label": nothing},
        {"action": "would-remove", "label": file_only},
    ]
    assert world.launchctl.calls == calls_before
    assert (world.agents / f"{file_only}.plist").exists()


def test_uninstall_of_one_label_keeps_the_other_jobs(tmp_path, capsys):
    world = weekend_world(tmp_path)
    capsys.readouterr()

    code = world.main("uninstall", RACE)

    assert code == 0
    assert rows(capsys) == [{"action": "removed", "label": RACE}]
    assert [path.name for path in world.plist_files()] == [f"{QUALIFYING}.plist"]
    assert list(world.launchctl.states) == [QUALIFYING]
    assert world.launchctl.calls[0] == ["print", f"gui/{UID}/{RACE}"]


THREE_JOBS = ("uninstall", "status", "status-with-a-bad-job")
CLOSED_OUTPUT_LINE = error_line("the output closed before all rows printed")


@pytest.mark.parametrize("case", THREE_JOBS)
def test_status_and_uninstall_go_on_when_the_output_closes(tmp_path, capsys, monkeypatch, case):
    world = World(tmp_path, [make_race(fp1=at(4, 9, 30), qualifying=at(5, 14), start=at(6, 13))])
    assert world.main("install") == 0
    world.launchctl.calls.clear()
    capsys.readouterr()
    if case == "status-with-a-bad-job":
        break_garbage(world, RACE)
    monkeypatch.setattr(sys, "stdout", BrokenStdout("write"))

    code = world.main("uninstall" if case == "uninstall" else "status")

    assert capsys.readouterr().err == CLOSED_OUTPUT_LINE
    if case == "uninstall":
        assert (code, world.plist_files(), world.launchctl.states) == (74, [], {})
        return
    reads = 2 if case == "status-with-a-bad-job" else 3
    assert world.launchctl.verbs() == ["print"] * reads
    assert code == (1 if case == "status-with-a-bad-job" else 74)


def test_a_job_file_with_a_label_of_129_characters_is_not_a_job(tmp_path, capsys):
    world = weekend_world(tmp_path)
    capsys.readouterr()
    too_long = world.agents / f"{PREFIX}2026-1-{'a' * 96}.plist"
    too_long.write_bytes((world.agents / f"{RACE}.plist").read_bytes())

    status = world.main("status")
    listed = [row["label"] for row in rows(capsys)]
    uninstall = world.main("uninstall")

    assert (status, uninstall) == (0, 0)
    assert listed == [QUALIFYING, RACE]
    assert world.plist_files() == [too_long]


def test_uninstall_of_a_label_that_launchd_holds_with_no_file_gives_removed(tmp_path, capsys):
    world = World(tmp_path)
    world.launchctl.states[RACE] = "idle"

    code = world.main("uninstall", RACE)

    assert code == 0
    assert rows(capsys) == [{"action": "removed", "label": RACE}]
    assert world.launchctl.states == {}


def test_uninstall_of_the_whole_list_stops_at_the_cap_and_exits_1(tmp_path, capsys):
    world = World(tmp_path)
    world.agents.mkdir()
    names = [f"{PREFIX}{1000 + number}-1-race" for number in range(sched.MAX_LISTED_JOBS + 1)]
    for name in names:
        (world.agents / f"{name}.plist").write_bytes(b"x")

    code = world.main("uninstall")

    captured = capsys.readouterr()
    assert code == 1
    assert rows_of(captured.out) == [{"action": "removed", "label": name} for name in names[:-1]]
    assert captured.err == error_line("more than 200 jobs are installed, the list holds the first 200")
    assert [path.stem for path in world.plist_files()] == [names[-1]]


def test_a_file_named_like_a_job_with_more_text_is_not_a_job(tmp_path, capsys):
    world = weekend_world(tmp_path)
    capsys.readouterr()
    old_copy = world.agents / f"{PREFIX}2026-1-race.old.plist"
    old_copy.write_bytes((world.agents / f"{RACE}.plist").read_bytes())

    status = world.main("status")
    listed = [row["label"] for row in rows(capsys)]
    uninstall = world.main("uninstall")

    assert (status, uninstall) == (0, 0)
    assert listed == [QUALIFYING, RACE]
    assert world.plist_files() == [old_copy]


# Text of the SPEC section "Texts that the tests pin" (F7-row). The limit is 64 KiB, and a job file has about 1 KB.
F7_ROW = '{"label": "dev.pitwall.feed-recorder.2026-23-race", "error": "unreadable property list"}'
JOB_FILE_LIMIT = 65536


def pad_job_file(world: World, label: str, size: int) -> None:
    """Pad a valid job file with spaces to `size` bytes. A property list ignores trailing white space."""
    path = world.agents / f"{label}.plist"
    payload = path.read_bytes()
    path.write_bytes(payload + b" " * (size - len(payload)))


@pytest.mark.parametrize(
    ("size", "code"), [(JOB_FILE_LIMIT, 0), (JOB_FILE_LIMIT + 1, 1)], ids=["at-the-limit", "one-over"]
)
def test_status_reads_a_job_file_up_to_the_limit(tmp_path, capsys, size, code):
    world = World(tmp_path, [make_race(start=at(6, 13))])
    assert world.main("install") == 0
    capsys.readouterr()
    pad_job_file(world, RACE, size)

    exit_code = world.main("status")

    shown = capsys.readouterr().out
    assert exit_code == code
    assert shown.count("\n") == 1
    assert (shown == F7_ROW + "\n") == (code == 1)
    assert list(json.loads(shown)) == (["label", "error"] if code else STATUS_KEYS)


# One change of the job file for each id: the item of ProgramArguments (2 is the Python, 4 is the recorder) and its text.
NOT_ABSOLUTE = {
    "python-relative": (2, ".venv/bin/python"),
    "recorder-relative": (4, "scripts/record_feed.py"),
    "python-empty": (2, ""),
    "recorder-empty": (4, ""),
}


@pytest.mark.parametrize(("item", "value"), NOT_ABSOLUTE.values(), ids=NOT_ABSOLUTE.keys())
def test_status_marks_a_job_not_runnable_when_a_path_is_not_absolute(tmp_path, capsys, monkeypatch, item, value):
    world = World(tmp_path, [make_race(start=at(6, 13))])
    assert world.main("install") == 0
    capsys.readouterr()

    def change(plist: dict[str, Any]) -> None:
        plist["ProgramArguments"][item] = value

    rewrite_plist(world, RACE, change)
    # A relative path then names a file that exists, so only the rule of the absolute path can refuse it.
    monkeypatch.chdir(world.repo)

    code = world.main("status")

    assert code == 0
    assert [row["runnable"] for row in rows(capsys)] == [False]
