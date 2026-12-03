"""AC-33: an access_token that is not visible ASCII is no token."""

import httpx
import pytest
from pacing_fakes import SECRET_PASSWORD, FakeClock, Recorder, data_or_token, token_answer

from pitwall.openf1.auth import OpenF1Credentials
from pitwall.openf1.client import OpenF1Client
from pitwall.openf1.errors import OpenF1LoginError
from pitwall.openf1.pacer import RequestPacer

CREDS = OpenF1Credentials(username="me", password=SECRET_PASSWORD)
MISSING = object()
BAD_TOKENS = [
    "",
    "tok-SECRET-2\nx",
    "tok-SECRET-2\r\n",
    "tok SECRET",
    "tok-SECRET-2\x00",
    "tok-SECRET-2\x7f",
    "tök-SECRET-2",
    "tok-SECRET-2\t",
    7,
    None,
    MISSING,
]
USABLE_TOKENS = ["tok-SECRET-2", "!", "~", "a.b-c_d~+/="]


def _client(rec: Recorder, clock: FakeClock) -> OpenF1Client:
    return OpenF1Client(transport=rec.transport, sleep=clock.sleep, credentials=CREDS, pacer=RequestPacer(clock=clock))


def _answer(token: object) -> httpx.Response:
    body = {} if token is MISSING else {"access_token": token}
    return httpx.Response(200, json=body)


@pytest.mark.parametrize("bad", BAD_TOKENS, ids=repr)
async def test_a_bad_token_is_a_failed_login_with_no_cause_no_context_and_one_request(bad):
    clock = FakeClock()
    rec = Recorder(lambda request: _answer(bad), clock)

    async with _client(rec, clock) as client:
        with pytest.raises(OpenF1LoginError) as info:
            await client.get_sessions("latest")

    assert str(info.value) == "OpenF1 login failed (HTTP 200)"
    assert (info.value.__cause__, info.value.__context__) == (None, None)
    assert [r.method for r in rec.requests] == ["POST"]
    assert "SECRET-2" not in repr(info.value)


@pytest.mark.parametrize("good", USABLE_TOKENS)
async def test_a_usable_token_logs_in_and_rides_in_the_header(good):
    clock = FakeClock()
    rec = Recorder(data_or_token(good), clock)

    async with _client(rec, clock) as client:
        await client.get_sessions("latest")

    assert [r.method for r in rec.requests] == ["POST", "GET"]
    assert rec.gets[0].headers["authorization"] == f"Bearer {good}"


async def test_a_refused_renewal_does_not_block_the_next_login():
    clock = FakeClock()
    answers = [token_answer("tok-first"), _answer("bad token")]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return answers.pop(0)
        return httpx.Response(200, json=[])

    rec = Recorder(handler, clock)
    async with _client(rec, clock) as client:
        await client.get_sessions("latest")
        clock.now = 3300.0
        with pytest.raises(OpenF1LoginError):
            await client.get_drivers(1)
        answers.append(token_answer("tok-second"))
        await client.get_drivers(1)

    assert [r.method for r in rec.requests] == ["POST", "GET", "POST", "POST", "GET"]
    assert rec.gets[0].headers["authorization"] == "Bearer tok-first"
    assert rec.gets[1].headers["authorization"] == "Bearer tok-second"


async def test_a_refused_renewal_keeps_the_old_token():
    clock = FakeClock()
    answers = [token_answer("tok-first"), _answer("bad token")]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return answers.pop(0) if answers else token_answer("tok-unplanned")
        return httpx.Response(200, json=[])

    rec = Recorder(handler, clock)
    async with _client(rec, clock) as client:
        await client.get_sessions("latest")
        clock.now = 3300.0
        with pytest.raises(OpenF1LoginError):
            await client.get_drivers(1)
        # Back before the renewal point, the client must send the stored token and log in no more.
        clock.now = 100.0
        await client.get_drivers(1)

    assert [r.method for r in rec.requests] == ["POST", "GET", "POST", "GET"]
    assert rec.gets[-1].headers["authorization"] == "Bearer tok-first"


async def test_mutation_m1_makes_the_refused_renewal_test_fail_on_an_assertion(monkeypatch):
    original = OpenF1Client._fetch_token

    async def forget_first(self, *args, **kwargs):
        self._token = None
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(OpenF1Client, "_fetch_token", forget_first)

    with pytest.raises(AssertionError):
        await test_a_refused_renewal_keeps_the_old_token()


async def test_mutation_m2_makes_the_refused_renewal_test_fail_on_an_assertion(monkeypatch):
    original = OpenF1Client._fetch_token

    async def replace_on_refusal(self, *args, **kwargs):
        try:
            return await original(self, *args, **kwargs)
        except OpenF1LoginError:
            self._token = "replaced"  # noqa: S105 - a test marker, not a credential
            raise

    monkeypatch.setattr(OpenF1Client, "_fetch_token", replace_on_refusal)

    with pytest.raises(AssertionError):
        await test_a_refused_renewal_keeps_the_old_token()
