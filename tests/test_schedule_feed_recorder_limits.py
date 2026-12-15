"""Limits of the feed recorder scheduler: the proxy setting of its client, the time limits and the job limit."""

import asyncio
import contextlib
import json
import signal
from collections.abc import Iterator, Sequence
from dataclasses import replace
from datetime import timedelta
from typing import Any

import httpx
import pytest
import schedule_feed_recorder as sched
from schedule_feed_fakes import World, abu_dhabi_weekend, no_real_world  # noqa: F401 - pytest finds the fixture by name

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
    assert sched.EXIT_CODES_TEXT == SCHED_EXIT_STEP3
