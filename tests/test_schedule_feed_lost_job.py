"""An install error after an accepted bootout says that launchd no longer holds the job, through main with a fake launchd."""

import errno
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
# The detail of each fault in its error line. The fake launchctl answers 5 with the text `boom`.
FAULT_TEXTS = {
    "print-refused": "cannot read the state of {label} from launchd (5): boom",
    "store-failed": "{label} cannot be stored: [Errno 28] No space left on device",
    "bootstrap-refused": "launchctl bootstrap gui/501 {plist} failed (5): boom",
    "bootout-refused": "launchctl bootout gui/501/{label} failed (5): boom",
    "still-held": "launchd still holds {label} after the bootout",
}
# The faults whose line gets the words after an accepted bootout. A refused bootout loses no job, and a job that
# launchd still holds is not lost.
WORDS_AFTER_BOOTOUT = {"print-refused", "store-failed", "bootstrap-refused"}
# The pinned lines, copied from the SPEC. `<agents>` stands for the folder of the job files of the test world.
GOLDEN = {
    "recorder-install-print-refused": (
        "schedule_feed_recorder: cannot read the state of dev.pitwall.feed-recorder.2026-23-race from launchd (5): boom, launchd no longer holds dev.pitwall.feed-recorder.2026-23-race"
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
    "recorder-selftest-print-refused": (
        "schedule_feed_recorder: cannot read the state of dev.pitwall.feed-recorder.selftest from launchd (5): boom, launchd no longer holds dev.pitwall.feed-recorder.selftest"
    ),
    "refresh-install-print-refused": (
        "schedule_feed_refresh: cannot read the state of dev.pitwall.feed-refresh from launchd (5): boom, launchd no longer holds dev.pitwall.feed-refresh"
    ),
}

GOLDEN_FRESH = {
    "fresh-bootstrap-refused": (
        "schedule_feed_recorder: launchctl bootstrap gui/501 <agents>/dev.pitwall.feed-recorder.2026-23-race.plist failed (5): boom"
    ),
    "fresh-store-failed": (
        "schedule_feed_recorder: dev.pitwall.feed-recorder.2026-23-race cannot be stored: [Errno 28] No space left on device"
    ),
}

# The one line of the refresh selftest, with no words (the old job goes before `install_job`).
REFRESH_SELFTEST_LINE = "schedule_feed_refresh: launchctl bootstrap gui/501 <agents>/dev.pitwall.feed-refresh.selftest.plist failed (5): boom"


def error_line(caller: Caller, fault: str, agents: Path, *, words: bool) -> str:
    """The stderr line of a fault, built from its pieces. `words` adds the words about a lost job."""
    label = caller.label
    detail = FAULT_TEXTS[fault].format(label=label, plist=f"{agents}/{label}.plist")
    return f"{caller.program}: {detail}{f', launchd no longer holds {label}' if words else ''}\n"


def job_file(world: World, caller: Caller) -> Path:
    return world.agents / f"{caller.label}.plist"


def fail_store(*args: object) -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


def inject(fault: str, world: World, caller: Caller, monkeypatch: pytest.MonkeyPatch) -> None:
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
    else:
        fake.refuse[fault.removesuffix("-refused")] = (5, "boom")


# One id for each fault and each caller.
LOST_CASES = {f"{fault}-{name}": (fault, name) for fault in FAULT_TEXTS for name in CALLERS}
FRESH_CASES = {f"{fault}-{name}": (fault, name) for fault in ("bootstrap-refused", "store-failed") for name in CALLERS}


@pytest.mark.parametrize(("fault", "name"), LOST_CASES.values(), ids=LOST_CASES.keys())
def test_an_install_error_after_an_accepted_bootout_says_that_launchd_no_longer_holds_the_job(
    tmp_path, capsys, monkeypatch, fault, name
):
    caller = CALLERS[name]
    world = caller.build(tmp_path)
    assert caller.run(world) == 0
    # The old bytes make the second run replace the file, so it reaches the bootout.
    job_file(world, caller).write_bytes(b"old-bytes")
    inject(fault, world, caller, monkeypatch)
    capsys.readouterr()

    code = caller.run(world)

    expected = error_line(caller, fault, world.agents, words=fault in WORDS_AFTER_BOOTOUT)
    assert code == 1
    assert capsys.readouterr().err == expected
    if f"{name}-{fault}" in GOLDEN:
        assert expected == GOLDEN[f"{name}-{fault}"].replace("<agents>", str(world.agents)) + "\n"


@pytest.mark.parametrize(("fault", "name"), FRESH_CASES.values(), ids=FRESH_CASES.keys())
def test_an_install_error_with_no_bootout_before_it_gets_no_words(tmp_path, capsys, monkeypatch, fault, name):
    caller = CALLERS[name]
    world = caller.build(tmp_path)
    inject(fault, world, caller, monkeypatch)

    code = caller.run(world)

    expected = error_line(caller, fault, world.agents, words=False)
    assert code == 1
    assert capsys.readouterr().err == expected
    assert world.launchctl.verbs().count("bootout") == 0
    if name == "recorder-install":
        assert expected == GOLDEN_FRESH[f"fresh-{fault}"].replace("<agents>", str(world.agents)) + "\n"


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
