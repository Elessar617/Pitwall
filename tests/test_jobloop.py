"""The job loop: a blocked name lookup holds neither the run nor the exit of the program."""

import asyncio
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import pitwall.jobloop as jobloop

SRC = Path(__file__).resolve().parents[1] / "src"

# The child program of the exit test blocks its lookup for BLOCK_S inside a time limit of 0.2 s, and it prints
# `timeout` when the limit stops the wait. The exit of the program must not wait for the lookup thread.
# A correct child ends in under 1 s. The child lasts BLOCK_S only when the program has the fault, and the test ends it
# after START_LIMIT_S. The wide margin on both sides keeps a slow Mac from failing a correct program.
BLOCK_S = 30
START_LIMIT_S = 10
CHILD = f"""
import asyncio, socket, sys, threading
sys.path.insert(0, sys.argv[1])
import pitwall.jobloop as jobloop

release = threading.Event()

def blocked(*args, **kwargs):
    release.wait({BLOCK_S})
    return []

socket.getaddrinfo = blocked

async def main():
    try:
        async with asyncio.timeout(0.2):
            await asyncio.get_running_loop().getaddrinfo("lookup.invalid", 80)
    except TimeoutError:
        print("timeout")

jobloop.run(main())
"""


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


async def look_up_within(limit_s: float) -> list[Any]:
    async with asyncio.timeout(limit_s):
        return await asyncio.get_running_loop().getaddrinfo("lookup.invalid", 80)


def test_run_gives_back_the_result_of_its_coroutine():
    async def answer() -> int:
        return 7

    assert jobloop.run(answer()) == 7


class Failure(Exception):
    """The error that a coroutine raises in a test."""


def test_run_raises_the_exception_of_its_coroutine():
    async def fail() -> None:
        raise Failure

    with pytest.raises(Failure):
        jobloop.run(fail())


def test_a_blocked_lookup_does_not_hold_the_run_past_its_time_limit(blocked_lookup):
    started = time.monotonic()

    with pytest.raises(TimeoutError):
        jobloop.run(look_up_within(0.2))

    assert time.monotonic() - started < 2


def test_a_lookup_that_fails_at_once_gives_its_error_to_the_coroutine(monkeypatch):
    def refuse(*args: Any, **kwargs: Any) -> list[Any]:
        raise socket.gaierror(socket.EAI_NONAME, "no such name")

    monkeypatch.setattr(socket, "getaddrinfo", refuse)

    # The limit of 2 s only ends a lost error, so that the test fails at once and does not hang.
    with pytest.raises(socket.gaierror):
        jobloop.run(look_up_within(2))


def test_a_lookup_that_answers_gives_its_answer_to_the_coroutine(monkeypatch):
    answer = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 80))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: answer)

    assert jobloop.run(look_up_within(2)) == answer


def test_a_program_with_a_blocked_lookup_exits_without_waiting_for_it():
    command = [sys.executable, "-I", "-c", CHILD, str(SRC)]
    started = time.monotonic()

    done = subprocess.run(command, capture_output=True, text=True, timeout=START_LIMIT_S, check=False)  # noqa: S603 - a fixed program with one path argument

    assert (done.returncode, done.stdout.strip(), done.stderr) == (0, "timeout", "")
    assert time.monotonic() - started < START_LIMIT_S


class Stop(BaseException):
    """An error that is no Exception, as KeyboardInterrupt and SystemExit are none."""


def test_run_gives_an_error_that_is_no_exception_from_a_thread_to_the_coroutine():
    def leave() -> None:
        raise Stop

    async def wait_for_the_thread() -> None:
        # The limit of 2 s only ends a lost error, so that the test fails at once and does not hang.
        async with asyncio.timeout(2):
            await asyncio.get_running_loop().run_in_executor(None, leave)

    with pytest.raises(Stop):
        jobloop.run(wait_for_the_thread())
