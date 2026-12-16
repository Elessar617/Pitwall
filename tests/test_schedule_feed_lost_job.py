"""An install error ends with the words of the last launchctl event, through main with a fake launchd."""

import errno
import operator
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import pytest
import schedule_feed_recorder as sched
from schedule_feed_fakes import (  # noqa: F401 - pytest finds the fixture by name
    World,
    at,
    make_race,
    no_real_world,
)

pytestmark = pytest.mark.usefixtures("no_real_world")

RECORDER_PROGRAM = "schedule_feed_recorder"
REFRESH_PROGRAM = "schedule_feed_refresh"
RACE_LABEL = "dev.pitwall.feed-recorder.2026-23-race"
SELFTEST_LABEL = "dev.pitwall.feed-recorder.selftest"
REFRESH_LABEL = "dev.pitwall.feed-refresh"


class Caller(NamedTuple):
    """One command that reaches `install_job`: its program name, its job label, a world with no job and how it runs."""

    program: str
    label: str
    build: Callable[[Path], World]
    run: Callable[[World], int]


CALLERS = {
    "recorder-install": Caller(
        RECORDER_PROGRAM,
        RACE_LABEL,
        lambda tmp_path: World(tmp_path, [make_race(start=at(6, 13))]),
        lambda world: world.main("install"),
    ),
    "recorder-selftest": Caller(RECORDER_PROGRAM, SELFTEST_LABEL, World, lambda world: world.main("selftest")),
    "refresh-install": Caller(REFRESH_PROGRAM, REFRESH_LABEL, World, lambda world: world.refresh("install")),
}
# The words at the end of an error line for each last launchctl event (table W of the SPEC).
WORDS = {
    "none": "",
    "accepted": ", launchd accepted the bootout of {label}",
    "released": ", launchd no longer holds {label}",
    "unknown": ", the state of {label} in launchd is not known",
}
# The detail of each fault in its error line. The fake launchctl answers 5 with the text `boom`. A timeout fault has
# the verb of its call before `-timeout`, and its detail comes from the text of a `TimeoutExpired`.
FAULT_TEXTS = {
    "print-refused": "cannot read the state of {label} from launchd (5): boom",
    "store-failed": "{label} cannot be stored: [Errno 28] No space left on device",
    "bootstrap-refused": "launchctl bootstrap gui/501 {plist} failed (5): boom",
    "bootout-refused": "launchctl bootout gui/501/{label} failed (5): boom",
    "still-held": "launchd still holds {label} after the bootout",
    "bootout-timeout": "cannot run launchctl: {timeout}",
    "bootstrap-timeout": "cannot run launchctl: {timeout}",
    "print-timeout": "cannot run launchctl: {timeout}",
}
# The row of table W for each fault when the old job goes first: the last event decides the words. A refused bootout
# loses no job, and a job that launchd still holds is not lost.
LOST_ROWS = {
    "print-refused": "accepted",
    "store-failed": "released",
    "bootstrap-refused": "released",
    "bootout-refused": "none",
    "still-held": "none",
    "bootout-timeout": "unknown",
    "bootstrap-timeout": "unknown",
    "print-timeout": "accepted",
}
# The same for a job that launchd does not hold: no bootout comes first. A print that times out is no event.
FRESH_ROWS = {
    "bootstrap-refused": "none",
    "store-failed": "none",
    "bootstrap-timeout": "unknown",
    "print-timeout": "none",
}
# The pinned lines, copied from the SPEC. `<agents>` stands for the folder of the job files of the test world, and
# `<launchctl>` for the program of launchctl.
GOLDEN = {
    "recorder-install-print-refused": (
        "schedule_feed_recorder: cannot read the state of dev.pitwall.feed-recorder.2026-23-race from launchd (5): boom, launchd accepted the bootout of dev.pitwall.feed-recorder.2026-23-race"
    ),
    "recorder-install-store-failed": (
        "schedule_feed_recorder: dev.pitwall.feed-recorder.2026-23-race cannot be stored: [Errno 28] No space left on device, launchd no longer holds dev.pitwall.feed-recorder.2026-23-race"
    ),
    "recorder-install-bootstrap-refused": (
        "schedule_feed_recorder: launchctl bootstrap gui/501 <agents>/dev.pitwall.feed-recorder.2026-23-race.plist failed (5): boom, launchd no longer holds dev.pitwall.feed-recorder.2026-23-race"
    ),
    "recorder-install-bootout-refused": (
        "schedule_feed_recorder: launchctl bootout gui/501/dev.pitwall.feed-recorder.2026-23-race failed (5): boom"
    ),
    "recorder-install-still-held": (
        "schedule_feed_recorder: launchd still holds dev.pitwall.feed-recorder.2026-23-race after the bootout"
    ),
    "recorder-install-bootout-timeout": (
        "schedule_feed_recorder: cannot run launchctl: Command '['<launchctl>', 'bootout', 'gui/501/dev.pitwall.feed-recorder.2026-23-race']' timed out after 30.0 seconds, the state of dev.pitwall.feed-recorder.2026-23-race in launchd is not known"
    ),
    "recorder-install-bootstrap-timeout": (
        "schedule_feed_recorder: cannot run launchctl: Command '['<launchctl>', 'bootstrap', 'gui/501', '<agents>/dev.pitwall.feed-recorder.2026-23-race.plist']' timed out after 30.0 seconds, the state of dev.pitwall.feed-recorder.2026-23-race in launchd is not known"
    ),
    "recorder-install-print-timeout": (
        "schedule_feed_recorder: cannot run launchctl: Command '['<launchctl>', 'print', 'gui/501/dev.pitwall.feed-recorder.2026-23-race']' timed out after 30.0 seconds, launchd accepted the bootout of dev.pitwall.feed-recorder.2026-23-race"
    ),
    "recorder-selftest-print-refused": (
        "schedule_feed_recorder: cannot read the state of dev.pitwall.feed-recorder.selftest from launchd (5): boom, launchd accepted the bootout of dev.pitwall.feed-recorder.selftest"
    ),
    "refresh-install-print-refused": (
        "schedule_feed_refresh: cannot read the state of dev.pitwall.feed-refresh from launchd (5): boom, launchd accepted the bootout of dev.pitwall.feed-refresh"
    ),
}

GOLDEN_FRESH = {
    "fresh-bootstrap-refused": (
        "schedule_feed_recorder: launchctl bootstrap gui/501 <agents>/dev.pitwall.feed-recorder.2026-23-race.plist failed (5): boom"
    ),
    "fresh-store-failed": (
        "schedule_feed_recorder: dev.pitwall.feed-recorder.2026-23-race cannot be stored: [Errno 28] No space left on device"
    ),
    "fresh-bootstrap-timeout": (
        "schedule_feed_recorder: cannot run launchctl: Command '['<launchctl>', 'bootstrap', 'gui/501', '<agents>/dev.pitwall.feed-recorder.2026-23-race.plist']' timed out after 30.0 seconds, the state of dev.pitwall.feed-recorder.2026-23-race in launchd is not known"
    ),
    "fresh-print-timeout": (
        "schedule_feed_recorder: cannot run launchctl: Command '['<launchctl>', 'print', 'gui/501/dev.pitwall.feed-recorder.2026-23-race']' timed out after 30.0 seconds"
    ),
}

# The line of the refresh selftest after a refused bootstrap, with no words (the old job goes before `install_job`).
REFRESH_SELFTEST_LINE = "schedule_feed_refresh: launchctl bootstrap gui/501 <agents>/dev.pitwall.feed-refresh.selftest.plist failed (5): boom"
# The line of the refresh selftest after a bootstrap that times out: the state of the job in launchd is not known.
REFRESH_SELFTEST_TIMEOUT_LINE = "schedule_feed_refresh: cannot run launchctl: Command '['<launchctl>', 'bootstrap', 'gui/501', '<agents>/dev.pitwall.feed-refresh.selftest.plist']' timed out after 30.0 seconds, the state of dev.pitwall.feed-refresh.selftest in launchd is not known"


def error_line(caller: Caller, fault: str, agents: Path, row: str) -> str:
    """The stderr line of a fault, built from its pieces. `row` names the words of table W at its end."""
    label = caller.label
    plist = f"{agents}/{label}.plist"
    verb = fault.removesuffix("-timeout")
    command = {
        "bootout": ["bootout", f"gui/501/{label}"],
        "bootstrap": ["bootstrap", "gui/501", plist],
        "print": ["print", f"gui/501/{label}"],
    }.get(verb, [])
    timeout = subprocess.TimeoutExpired([sched.LAUNCHCTL, *command], sched.LAUNCHCTL_TIMEOUT_S)
    detail = FAULT_TEXTS[fault].format(label=label, plist=plist, timeout=timeout)
    return f"{caller.program}: {detail}{WORDS[row].format(label=label)}\n"


def job_file(world: World, caller: Caller) -> Path:
    return world.agents / f"{caller.label}.plist"


def fail_store(*args: object) -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


def time_out(world: World, monkeypatch: pytest.MonkeyPatch, verb: str, after: str | None) -> None:
    """Make each `verb` call time out once the `after` verb has run (at once for None), through the real `run_launchctl`."""
    fake = world.launchctl
    started = after is None

    def timed_out(command: list[str], **kwargs: float) -> None:
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    def launchctl(args):
        nonlocal started
        if args[0] == verb and started:
            return sched.run_launchctl(args)
        done = fake(args)
        started = started or args[0] == after
        return done

    monkeypatch.setattr(subprocess, "run", timed_out)
    monkeypatch.setattr(world, "launchctl", launchctl)


def inject(fault: str, world: World, caller: Caller, monkeypatch: pytest.MonkeyPatch, *, lost: bool) -> None:
    """Make the next command meet the fault. A refused `print` comes after the `bootout` call, not before it."""
    fake = world.launchctl
    if fault == "print-refused":

        def after_bootout(args):
            done = fake(args)
            if args[0] == "bootout":
                fake.refuse_print_of[caller.label] = (5, "boom")
            return done

        monkeypatch.setattr(world, "launchctl", after_bootout)
    elif fault == "store-failed":
        monkeypatch.setattr(sched, "replace_file", fail_store)
    elif fault == "still-held":
        fake.stuck.add(caller.label)
    elif fault.endswith("-timeout"):
        verb = fault.removesuffix("-timeout")
        time_out(world, monkeypatch, verb, "bootout" if verb == "print" and lost else None)
    else:
        fake.refuse[fault.removesuffix("-refused")] = (5, "boom")


# One id for each fault and each caller.
LOST_CASES = {f"{fault}-{name}": (fault, name) for fault in LOST_ROWS for name in CALLERS}
FRESH_CASES = {f"{fault}-{name}": (fault, name) for fault in FRESH_ROWS for name in CALLERS}


def test_run_launchctl_gives_a_launch_timeout_error_for_a_timeout_only(monkeypatch):
    def timed_out(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    def cannot_start(command, **kwargs):
        raise FileNotFoundError(errno.ENOENT, "No such file or directory")

    monkeypatch.setattr(subprocess, "run", timed_out)
    with pytest.raises(sched.LaunchdError) as timeout:
        sched.run_launchctl(["print", "gui/501/x"])
    monkeypatch.setattr(subprocess, "run", cannot_start)
    with pytest.raises(sched.LaunchdError) as unstartable:
        sched.run_launchctl(["print", "gui/501/x"])

    assert isinstance(timeout.value, sched.LaunchTimeoutError)
    assert not isinstance(unstartable.value, sched.LaunchTimeoutError)
    assert str(timeout.value).startswith("cannot run launchctl: Command ")
    assert str(unstartable.value).startswith("cannot run launchctl: ")


@pytest.mark.parametrize(("fault", "name"), LOST_CASES.values(), ids=LOST_CASES.keys())
def test_an_install_error_ends_with_the_words_of_the_last_launchctl_event(tmp_path, capsys, monkeypatch, fault, name):
    caller = CALLERS[name]
    world = caller.build(tmp_path)
    assert caller.run(world) == 0
    # The old bytes make the second run replace the file, so it reaches the bootout.
    job_file(world, caller).write_bytes(b"old-bytes")
    inject(fault, world, caller, monkeypatch, lost=True)
    capsys.readouterr()

    code = caller.run(world)

    expected = error_line(caller, fault, world.agents, LOST_ROWS[fault])
    assert code == 1
    assert capsys.readouterr().err == expected
    if f"{name}-{fault}" in GOLDEN:
        golden = (
            GOLDEN[f"{name}-{fault}"].replace("<agents>", str(world.agents)).replace("<launchctl>", sched.LAUNCHCTL)
        )
        assert expected == golden + "\n"


@pytest.mark.parametrize(("fault", "name"), FRESH_CASES.values(), ids=FRESH_CASES.keys())
def test_an_install_error_on_a_job_that_launchd_does_not_hold_ends_with_the_words_of_its_own_event(
    tmp_path, capsys, monkeypatch, fault, name
):
    caller = CALLERS[name]
    world = caller.build(tmp_path)
    fake = world.launchctl
    inject(fault, world, caller, monkeypatch, lost=False)

    code = caller.run(world)

    expected = error_line(caller, fault, world.agents, FRESH_ROWS[fault])
    assert code == 1
    assert capsys.readouterr().err == expected
    assert fake.verbs().count("bootout") == 0
    if name == "recorder-install":
        golden = (
            GOLDEN_FRESH[f"fresh-{fault}"]
            .replace("<agents>", str(world.agents))
            .replace("<launchctl>", sched.LAUNCHCTL)
        )
        assert expected == golden + "\n"


def test_the_refresh_selftest_gets_no_words_because_its_old_job_goes_before_install_job(tmp_path, capsys):
    world = World(tmp_path)
    assert world.refresh("selftest") == 0
    world.launchctl.refuse["bootstrap"] = (5, "boom")
    capsys.readouterr()

    code = world.refresh("selftest")

    # The `uninstall_job` call does the bootout, so `install_job` finds an absent job and makes no bootout itself.
    assert code == 1
    assert world.launchctl.verbs().count("bootout") == 1
    assert capsys.readouterr().err == REFRESH_SELFTEST_LINE.replace("<agents>", str(world.agents)) + "\n"


def test_the_refresh_selftest_says_that_the_state_is_not_known_after_a_bootstrap_timeout(tmp_path, capsys, monkeypatch):
    world = World(tmp_path)
    assert world.refresh("selftest") == 0
    fake = world.launchctl
    time_out(world, monkeypatch, "bootstrap", None)
    capsys.readouterr()

    code = world.refresh("selftest")

    assert code == 1
    assert fake.verbs().count("bootout") == 1
    golden = REFRESH_SELFTEST_TIMEOUT_LINE.replace("<agents>", str(world.agents)).replace(
        "<launchctl>", sched.LAUNCHCTL
    )
    assert capsys.readouterr().err == golden + "\n"


# The words of table W, copied from the SPEC. `{label}` stands for the label of the job.
EVENT_WORD_TEXTS = {
    "accepted": ", launchd accepted the bootout of {label}",
    "released": ", launchd no longer holds {label}",
    "unknown": ", the state of {label} in launchd is not known",
}


def test_the_table_of_event_words_holds_the_three_texts_of_table_w():
    assert dict(sched.EVENT_WORDS) == EVENT_WORD_TEXTS


# One change of the table for each id. A read-only table refuses each of them with a TypeError.
EVENT_WORD_CHANGES = {
    "change-a-word": lambda table: operator.setitem(table, "accepted", ", changed"),
    "add-a-word": lambda table: operator.setitem(table, "other", ", other"),
    "delete-a-word": lambda table: operator.delitem(table, "unknown"),
}


@pytest.mark.parametrize("change", EVENT_WORD_CHANGES.values(), ids=EVENT_WORD_CHANGES.keys())
def test_the_table_of_event_words_cannot_change_at_run_time(change):
    with pytest.raises(TypeError):
        change(sched.EVENT_WORDS)
