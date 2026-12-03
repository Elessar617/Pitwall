"""AC-37: the crash output of an error that leaves the client holds no secret.

Textual renders a crash with the locals of every frame. These tests render the error the same
way. Each made-up secret lives in a module constant: a local of a test would show up in the
render, and so would a field of a dataclass that a local holds.
"""

import io
from unittest import mock

import httpx
import pytest
import rich
from pacing_fakes import FakeClock, Recorder
from rich.console import Console
from rich.traceback import Traceback

from pitwall.openf1 import client as client_module
from pitwall.openf1.auth import OpenF1Credentials
from pitwall.openf1.client import OpenF1Client
from pitwall.openf1.pacer import RequestPacer

USERNAME = "user-SECRET-0"
PASSWORD = "pw-SECRET-1"  # noqa: S105 - made-up test value
TOKEN = "tok-SECRET-2"  # noqa: S105 - made-up test value
SECOND_TOKEN = "tok-SECRET-3"  # noqa: S105 - made-up test value
LEAK = "LEAKME\nx"
# A module constant: a local of a test would show up in the render. The pad nests 200000 levels deep.
DEEP_TOKEN_BODY = ('{"access_token": "' + TOKEN + '", "pad": ' + "[" * 200000).encode()
# A data answer of 200000 opening brackets: the JSON decoder fails with a RecursionError.
DEEP_DATA_BODY = ("[" * 200000).encode()
# A token answer with a usable token and 300 bytes of padding. The test patches the limit to 100 bytes.
BIG_TOKEN_BODY = ('{"access_token": "' + TOKEN + '", "pad": "' + "x" * 300 + '"}').encode()
SMALL_LIMIT = 100
CREDS = OpenF1Credentials(username=USERNAME, password=PASSWORD)
BAD_CREDS = OpenF1Credentials(username=USERNAME, password=PASSWORD + "\udcff")
SECRETS = ("user-SECRET-0", "pw-SECRET-1", "tok-SECRET-2", "tok-SECRET-3", "LEAKME")


def _token_one() -> httpx.Response:
    return httpx.Response(200, json={"access_token": TOKEN, "expires_in": 3600})


def _token_two() -> httpx.Response:
    return httpx.Response(200, json={"access_token": SECOND_TOKEN, "expires_in": 3600})


def _token_leak() -> httpx.Response:
    return httpx.Response(200, json={"access_token": LEAK})


def _token_deep() -> httpx.Response:
    return httpx.Response(200, content=DEEP_TOKEN_BODY)


def _data_deep() -> httpx.Response:
    return httpx.Response(200, content=DEEP_DATA_BODY)


def _token_big() -> httpx.Response:
    return httpx.Response(200, content=BIG_TOKEN_BODY)


def _unauthorized() -> httpx.Response:
    return httpx.Response(401, json={})


def _empty() -> httpx.Response:
    return httpx.Response(200, json=[])


def _boom() -> httpx.Response:
    raise RuntimeError(PASSWORD)


def _plain_boom() -> httpx.Response:
    raise RuntimeError("boom")


def _refused() -> httpx.Response:
    raise httpx.ConnectError("refused")


def _scripted(posts, gets):
    """A handler that pops the next answer of the POST list or of the GET list and calls it."""

    def handler(request: httpx.Request) -> httpx.Response:
        return (posts if request.method == "POST" else gets).pop(0)()

    return handler


def _client(posts, gets, clock: FakeClock, creds: OpenF1Credentials = CREDS) -> OpenF1Client:
    rec = Recorder(_scripted(posts, gets), clock)
    return OpenF1Client(transport=rec.transport, sleep=clock.sleep, credentials=creds, pacer=RequestPacer(clock=clock))


async def case_a() -> None:
    clock = FakeClock()
    async with _client([_boom], [], clock) as client:
        await client.get_sessions("latest")


async def case_a_plain() -> None:
    clock = FakeClock()
    async with _client([_plain_boom], [], clock) as client:
        await client.get_sessions("latest")


async def case_b() -> None:
    clock = FakeClock()
    async with _client([_refused], [], clock) as client:
        await client.get_sessions("latest")


async def case_c() -> None:
    clock = FakeClock()
    async with _client([_token_one], [], clock, BAD_CREDS) as client:
        await client.get_sessions("latest")


async def case_d() -> None:
    clock = FakeClock()
    async with _client([_token_one], [_boom], clock) as client:
        await client.get_sessions("latest")


async def case_e() -> None:
    clock = FakeClock()
    async with _client([_token_one, _token_two], [_unauthorized, _boom], clock) as client:
        await client.get_sessions("latest")


async def case_f() -> None:
    clock = FakeClock()
    async with _client([_token_one, _boom], [_empty], clock) as client:
        await client.get_sessions("latest")
        clock.now = 3300.0
        await client.get_sessions("latest")


async def case_g() -> None:
    clock = FakeClock()
    async with _client([_token_leak], [], clock) as client:
        await client.get_sessions("latest")


async def case_h() -> None:
    clock = FakeClock()
    async with _client([_token_deep], [], clock) as client:
        await client.get_sessions("latest")


async def case_i() -> None:
    clock = FakeClock()
    async with _client([_token_one], [_data_deep], clock) as client:
        await client.get_sessions("latest")


async def case_j() -> None:
    clock = FakeClock()
    with mock.patch.object(client_module, "MAX_BODY_BYTES", SMALL_LIMIT):
        async with _client([_token_big], [], clock) as client:
            await client.get_sessions("latest")


CASES = [case_a, case_b, case_c, case_d, case_e, case_f, case_g, case_h, case_i, case_j]


async def render_crash(scenario) -> str:
    """Run the scenario and render the error as Textual renders a crash (`App._fatal_error`)."""
    try:
        await scenario()
    except Exception:
        console = Console(width=200, record=True, file=io.StringIO())
        console.print(Traceback(show_locals=True, width=None, locals_max_length=5, suppress=[rich]))
        return console.export_text()
    pytest.fail("the scenario raised nothing")


@pytest.mark.parametrize("scenario", CASES, ids=lambda case: case.__name__)
async def test_the_crash_output_holds_no_secret(scenario):
    text = await render_crash(scenario)

    assert text
    assert [secret for secret in SECRETS if secret in text] == []


async def test_the_crash_output_of_an_unexpected_error_names_its_class():
    text = await render_crash(case_a)

    assert "OpenF1UnexpectedError" in text


async def test_without_the_guard_the_crash_output_shows_the_password(monkeypatch):
    async def pass_through(call):
        return await call()

    monkeypatch.setattr(client_module, "_contained", pass_through)

    text = await render_crash(case_a_plain)

    assert PASSWORD in text


async def test_the_crash_output_of_a_deep_token_answer_holds_no_run_of_brackets():
    text = await render_crash(case_h)

    assert "[" * 8 not in text


async def test_without_the_catch_the_crash_output_shows_the_token_of_a_deep_answer(monkeypatch):
    def no_catch(response):
        response.json()

    monkeypatch.setattr(client_module, "_parse_token_answer", no_catch)

    text = await render_crash(case_h)

    assert TOKEN in text


async def test_the_crash_output_of_a_deep_data_answer_holds_no_run_of_brackets():
    text = await render_crash(case_i)

    assert text
    assert "[" * 8 not in text
