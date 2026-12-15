"""Limits of the feed recorder scheduler: the proxy setting of its client, the time limits and the job limit."""

import asyncio
import contextlib
import json
import signal
import socket
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from datetime import timedelta
from typing import Any

import httpx
import pytest
import schedule_feed_recorder as sched
from schedule_feed_fakes import (  # noqa: F401 - pytest finds the fixture by name
    World,
    abu_dhabi_weekend,
    at,
    make_race,
    no_real_world,
)

pytestmark = pytest.mark.usefixtures("no_real_world")

# The five jobs of abu_dhabi_weekend() in label order, which is also the order of the install.
LABELS = [
    f"dev.pitwall.feed-recorder.2026-23-{kind}"
    for kind in ("practice-1", "practice-2", "practice-3", "qualifying", "race")
]
# Texts of the SPEC section "Texts that the tests pin". Each ends with a line feed on stderr.
L1 = "schedule_feed_recorder: cannot read the schedule of 2026: no answer in 0.05 s\n"
L2_START = "schedule_feed_recorder: the run reached its limit of 600 s before launchctl "
SCHED_EXIT_STEP3 = (
    "0 done, 1 launchd refused a job or a job could not be stored or the run reached its time limit or `status` found a bad job, "
    "2 usage, 3 nothing to do, 4 the schedule could not be read or took too long, 70 internal error, "
    "74 the output closed before all rows printed"
)


@contextlib.contextmanager
def within_5_seconds() -> Iterator[None]:
    """Fail the test when the block runs longer than 5 s, so a missing limit fails and does not hang the run."""

    def fail(signum: int, frame: object) -> None:
        pytest.fail("the call did not stop at its limit within 5 s")

    old = signal.signal(signal.SIGALRM, fail)
    signal.alarm(5)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def hanging_transport() -> httpx.MockTransport:
    """A Jolpica that never answers: the handler waits on an event that nobody sets."""

    async def hang(request: httpx.Request) -> httpx.Response:
        await asyncio.Event().wait()
        return httpx.Response(500)

    return httpx.MockTransport(hang)


def moving_env(world: World, *, per_call: timedelta, fetch_jump: timedelta) -> sched.Env:
    """The env of a world whose clock moves after each fetch and after each launchctl call."""
    base = world.env()

    def launchctl(args: Sequence[str]) -> Any:
        done = base.launchctl(args)
        world.now += per_call
        return done

    def fetch(year: int) -> list:
        races = base.fetch(year)
        world.now += fetch_jump
        return races

    return replace(base, launchctl=launchctl, fetch=fetch)


def test_the_schedule_fetch_builds_its_client_with_trust_env_false(monkeypatch):
    seen: list[bool] = []

    class Spy(sched.JolpicaClient):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            seen.append(self._client.trust_env)

    monkeypatch.setattr(sched, "JolpicaClient", Spy)
    transport = httpx.MockTransport(lambda request: httpx.Response(500))

    with pytest.raises(sched.ScheduleReadError):
        sched.fetch_races(2026, transport=transport)

    assert seen == [False]


def test_one_season_read_stops_at_its_limit():
    with within_5_seconds(), pytest.raises(sched.ScheduleReadError) as raised:
        sched.fetch_races(2026, transport=hanging_transport(), limit_s=0.05)

    assert str(raised.value) == L1.removeprefix("schedule_feed_recorder: ").removesuffix("\n")
    assert raised.value.exit_code == 4


@pytest.fixture
def blocked_lookup(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Make each name lookup wait for up to 5 s, and let the lookup threads go at the end of the test."""
    release = threading.Event()

    def block(*args: Any, **kwargs: Any) -> list[Any]:
        release.wait(5)
        return []

    monkeypatch.setattr(socket, "getaddrinfo", block)
    yield
    release.set()


def test_one_season_read_stops_at_its_limit_when_a_name_lookup_blocks(blocked_lookup):
    started = time.monotonic()

    with pytest.raises(sched.ScheduleReadError):
        sched.fetch_races(2026, limit_s=0.2)

    assert time.monotonic() - started < 2


def test_a_read_with_no_limit_given_uses_the_limit_of_120_s_and_names_it_in_its_error(monkeypatch):
    seen: list[float] = []

    async def stops_at_its_limit(year: int, transport: Any, sleep: Any, limit_s: float) -> list:
        seen.append(limit_s)
        raise TimeoutError

    monkeypatch.setattr(sched, "_get_races", stops_at_its_limit)

    with pytest.raises(sched.ScheduleReadError) as raised:
        sched.fetch_races(2026)

    assert seen == [120.0]
    assert str(raised.value) == "cannot read the schedule of 2026: no answer in 120 s"


def test_install_exits_4_when_the_schedule_read_stops_at_its_limit(tmp_path, capsys):
    world = World(tmp_path, [abu_dhabi_weekend()])
    env = replace(world.env(), fetch=lambda year: sched.fetch_races(year, transport=hanging_transport(), limit_s=0.05))

    with within_5_seconds():
        code = sched.main(["install"], env)

    captured = capsys.readouterr()
    assert (code, captured.out, captured.err) == (4, "", L1)
    assert world.launchctl.calls == []


def _after_one_job() -> dict[str, Any]:
    names = ", ".join(LABELS[1:])
    return {
        "per_call": timedelta(seconds=200),
        "fetch_jump": timedelta(),
        "argv": ["install"],
        "code": 1,
        "err": f"{L2_START}bootstrap, jobs not installed: {names}\n",
        "verbs": ["print", "bootstrap", "print"],
        "installed": LABELS[:1],
        "actions": ["installed"],
    }


def _before_the_first_call(jump: timedelta) -> dict[str, Any]:
    return {
        "per_call": timedelta(),
        "fetch_jump": jump,
        "argv": ["install"],
        "code": 1,
        "err": f"{L2_START}print, jobs not installed: {', '.join(LABELS)}\n",
        "verbs": [],
        "installed": [],
        "actions": [],
    }


CLOCK_CASES = {
    "after-one-job": _after_one_job(),
    "before-the-first-call": _before_the_first_call(timedelta(seconds=580)),
    "exactly-30-s-left": {
        "per_call": timedelta(),
        "fetch_jump": timedelta(seconds=570),
        "argv": ["install"],
        "code": 0,
        "err": "",
        "verbs": ["print", "bootstrap"] * 5,
        "installed": LABELS,
        "actions": ["installed"] * 5,
    },
    "under-30-s-left": _before_the_first_call(timedelta(seconds=570, microseconds=1)),
    "dry-run": {
        "per_call": timedelta(),
        "fetch_jump": timedelta(seconds=1000),
        "argv": ["install", "--dry-run"],
        "code": 0,
        "err": "",
        "verbs": [],
        "installed": [],
        "actions": ["would-install"] * 5,
    },
}


@pytest.mark.parametrize("case", CLOCK_CASES.values(), ids=CLOCK_CASES.keys())
def test_an_install_run_stops_at_its_time_limit(tmp_path, capsys, case):
    world = World(tmp_path, [abu_dhabi_weekend()])
    env = moving_env(world, per_call=case["per_call"], fetch_jump=case["fetch_jump"])

    code = sched.main(case["argv"], env)

    captured = capsys.readouterr()
    rows = [json.loads(line) for line in captured.out.splitlines()]
    assert code == case["code"]
    assert captured.err == case["err"]
    assert world.launchctl.verbs() == case["verbs"]
    assert [row["action"] for row in rows] == case["actions"]
    assert [path.stem for path in world.plist_files()] == case["installed"]
    assert sorted(world.launchctl.states) == case["installed"]


def test_the_run_limit_leaves_room_for_two_reads_and_one_launchctl_call():
    assert sched.RUN_LIMIT_S == 600.0
    assert sched.FETCH_LIMIT_S == 120.0
    assert 2 * sched.FETCH_LIMIT_S + sched.LAUNCHCTL_TIMEOUT_S < sched.RUN_LIMIT_S


def test_the_scheduler_exit_text_names_the_time_limit():
    # Step 4 added the words of the job limit at code 2, so this test takes them out and checks the text of step 3.
    assert sched.EXIT_CODES_TEXT.replace("2 usage or too many jobs", "2 usage") == SCHED_EXIT_STEP3


L3 = (
    "schedule_feed_recorder: 201 jobs would be installed, the limit is 200, "
    "run `uv run python scripts/schedule_feed_recorder.py uninstall` and then `install` again\n"
)
L4 = (
    "schedule_feed_recorder: more than 200 jobs would be installed, the limit is 200, "
    "run `uv run python scripts/schedule_feed_recorder.py uninstall` and then `install` again\n"
)
SCHED_EXIT = (
    "0 done, 1 launchd refused a job or a job could not be stored or the run reached its time limit or `status` found a bad job, "
    "2 usage or too many jobs, 3 nothing to do, 4 the schedule could not be read or took too long, 70 internal error, "
    "74 the output closed before all rows printed"
)


def plant_jobs(world: World, recorder_jobs: int, other_files: int = 0) -> None:
    """Put old recorder job files and other launch agents in the agents folder. Only the names matter."""
    world.agents.mkdir(parents=True, exist_ok=True)
    for number in range(recorder_jobs):
        (world.agents / f"dev.pitwall.feed-recorder.2027-1-job-{number}.plist").write_bytes(b"x")
    for number in range(other_files):
        (world.agents / f"other.{number}.plist").write_bytes(b"x")


# The plan has one job, the race. `files` counts the old recorder job files, and `others` the other launch agents.
JOB_LIMIT_CASES = {
    "one-over": {"files": 200, "argv": ["install"], "code": 2, "err": L3, "actions": []},
    # The race job is installed first, so its file is the 201st. It sorts first, so the list of 200 labels holds it, and
    # the planned label adds nothing: only the flag `truncated` makes the run refuse.
    "more-than-200-files": {
        "files": 200,
        "argv": ["install"],
        "code": 2,
        "err": L4,
        "actions": [],
        "first_install": True,
    },
    "dry-run": {"files": 200, "argv": ["install", "--dry-run"], "code": 2, "err": L3, "actions": []},
    "exactly-200": {"files": 199, "argv": ["install"], "code": 0, "err": "", "actions": ["installed"]},
    "planned-job-counts-once": {
        "files": 199,
        "argv": ["install"],
        "code": 0,
        "err": "",
        "actions": ["unchanged"],
        "first_install": True,
    },
    "other-launch-agents": {
        "files": 0,
        "others": 250,
        "argv": ["install"],
        "code": 0,
        "err": "",
        "actions": ["installed"],
    },
}


@pytest.mark.parametrize("case", JOB_LIMIT_CASES.values(), ids=JOB_LIMIT_CASES.keys())
def test_install_refuses_a_run_that_would_pass_the_job_limit(tmp_path, capsys, case):
    world = World(tmp_path, [make_race(start=at(6, 13))])
    if case.get("first_install"):
        assert world.main("install") == 0
    plant_jobs(world, case["files"], case.get("others", 0))
    if case.get("others"):
        (world.agents / "dev.pitwall.feed-refresh.plist").write_bytes(b"x")
    files_before = [path.name for path in world.plist_files()]
    capsys.readouterr()
    world.launchctl.calls.clear()

    code = world.main(*case["argv"])

    captured = capsys.readouterr()
    rows = [json.loads(line) for line in captured.out.splitlines()]
    assert code == case["code"]
    assert captured.err == case["err"]
    assert [row["action"] for row in rows] == case["actions"]
    if case["code"] == 2:
        assert world.launchctl.calls == []
        assert [path.name for path in world.plist_files()] == files_before


def test_the_scheduler_exit_text_names_the_job_limit():
    assert sched.EXIT_CODES_TEXT == SCHED_EXIT


RACE_LABEL = "dev.pitwall.feed-recorder.2026-23-race"


def jumping_env(world: World, after: Callable[[Sequence[str], Any], bool]) -> sched.Env:
    """The env of a world whose clock jumps 599 s once, after the first launchctl call that `after` accepts."""
    base = world.env()
    jumped = False

    def launchctl(args: Sequence[str]) -> Any:
        nonlocal jumped
        done = base.launchctl(args)
        if not jumped and after(args, done):
            jumped = True
            world.now += timedelta(seconds=599)
        return done

    return replace(base, launchctl=launchctl)


# Lines of the SPEC section "Texts that the tests pin" (F5). `stale` names the jobs whose file holds other bytes.
LOST_JOB_CASES = {
    "after-bootout": {
        "races": [make_race(start=at(6, 13))],
        "stale": [RACE_LABEL],
        "after": lambda args, done: args[0] == "bootout",
        "verbs": ["print", "bootout"],
        "err": "schedule_feed_recorder: the run reached its limit of 600 s before launchctl print, jobs not installed: dev.pitwall.feed-recorder.2026-23-race, launchd accepted the bootout of dev.pitwall.feed-recorder.2026-23-race\n",
    },
    "at-bootstrap": {
        "races": [make_race(start=at(6, 13))],
        "stale": [RACE_LABEL],
        "after": lambda args, done: args[0] == "print" and done.returncode == sched.LAUNCHD_NO_SERVICE,
        "verbs": ["print", "bootout", "print", "print"],
        "err": "schedule_feed_recorder: the run reached its limit of 600 s before launchctl bootstrap, jobs not installed: dev.pitwall.feed-recorder.2026-23-race, launchd no longer holds dev.pitwall.feed-recorder.2026-23-race\n",
    },
    "before-bootout": {
        "races": [make_race(start=at(6, 13))],
        "stale": [RACE_LABEL],
        "after": lambda args, done: args[0] == "print",
        "verbs": ["print"],
        "err": "schedule_feed_recorder: the run reached its limit of 600 s before launchctl bootout, jobs not installed: dev.pitwall.feed-recorder.2026-23-race\n",
    },
    "second-of-five": {
        "races": [abu_dhabi_weekend()],
        "stale": [LABELS[1]],
        "after": lambda args, done: args[0] == "bootout",
        "verbs": ["print", "print", "bootout"],
        "err": "schedule_feed_recorder: the run reached its limit of 600 s before launchctl print, jobs not installed: dev.pitwall.feed-recorder.2026-23-practice-2, dev.pitwall.feed-recorder.2026-23-practice-3, dev.pitwall.feed-recorder.2026-23-qualifying, dev.pitwall.feed-recorder.2026-23-race, launchd accepted the bootout of dev.pitwall.feed-recorder.2026-23-practice-2\n",
    },
    "flag-resets": {
        "races": [abu_dhabi_weekend()],
        "stale": [LABELS[0]],
        "after": lambda args, done: args[0] == "bootstrap",
        "verbs": ["print", "bootout", "print", "print", "bootstrap"],
        "err": "schedule_feed_recorder: the run reached its limit of 600 s before launchctl print, jobs not installed: dev.pitwall.feed-recorder.2026-23-practice-2, dev.pitwall.feed-recorder.2026-23-practice-3, dev.pitwall.feed-recorder.2026-23-qualifying, dev.pitwall.feed-recorder.2026-23-race\n",
    },
}


@pytest.mark.parametrize("case", LOST_JOB_CASES.values(), ids=LOST_JOB_CASES.keys())
def test_a_run_limit_line_says_that_launchd_lost_the_old_job(tmp_path, capsys, case):
    world = World(tmp_path, case["races"])
    assert world.main("install") == 0
    for label in case["stale"]:
        (world.agents / f"{label}.plist").write_bytes(b"old-bytes")
    capsys.readouterr()
    world.launchctl.calls.clear()

    code = sched.main(["install"], jumping_env(world, case["after"]))

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err == case["err"]
    assert world.launchctl.verbs() == case["verbs"]


def env_that_moves(world: World, move: Callable[[], None]) -> sched.Env:
    """The env of a world where `move` runs after each launchctl call."""
    base = world.env()

    def launchctl(args: Sequence[str]) -> Any:
        done = base.launchctl(args)
        move()
        return done

    return replace(base, launchctl=launchctl)


def test_the_run_deadline_ignores_a_wall_clock_that_steps_back(tmp_path, capsys):
    world = World(tmp_path, [abu_dhabi_weekend()])

    def step_back() -> None:
        world.now += timedelta(seconds=200)
        world.wall_offset_s -= 7200.0

    code = sched.main(["install"], env_that_moves(world, step_back))

    assert code == 1
    assert (
        capsys.readouterr().err
        == "schedule_feed_recorder: the run reached its limit of 600 s before launchctl bootstrap, jobs not installed: dev.pitwall.feed-recorder.2026-23-practice-2, dev.pitwall.feed-recorder.2026-23-practice-3, dev.pitwall.feed-recorder.2026-23-qualifying, dev.pitwall.feed-recorder.2026-23-race\n"
    )
    assert world.launchctl.verbs() == ["print", "bootstrap", "print"]
    assert [path.stem for path in world.plist_files()] == LABELS[:1]


def test_the_run_deadline_counts_time_that_only_the_run_clock_shows(tmp_path, capsys):
    world = World(tmp_path, [abu_dhabi_weekend()])

    def sleep() -> None:
        world.slept_s += 1000.0

    code = sched.main(["install"], env_that_moves(world, sleep))

    assert code == 1
    assert (
        capsys.readouterr().err
        == "schedule_feed_recorder: the run reached its limit of 600 s before launchctl bootstrap, jobs not installed: dev.pitwall.feed-recorder.2026-23-practice-1, dev.pitwall.feed-recorder.2026-23-practice-2, dev.pitwall.feed-recorder.2026-23-practice-3, dev.pitwall.feed-recorder.2026-23-qualifying, dev.pitwall.feed-recorder.2026-23-race\n"
    )
    assert world.launchctl.verbs() == ["print"]
    assert world.plist_files() == []


def test_the_real_env_reads_clock_monotonic_for_the_run_clock(monkeypatch):
    seen: list[int] = []

    def spy(clock_id: int) -> float:
        seen.append(clock_id)
        return 12.5

    monkeypatch.setattr(sched.time, "clock_gettime", spy)

    assert sched.real_env().run_clock() == 12.5
    assert seen == [time.CLOCK_MONOTONIC]
