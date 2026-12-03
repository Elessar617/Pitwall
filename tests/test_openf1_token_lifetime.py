"""AC-32: the token lifetime never raises. A bad expires_in means 3600 s."""

import json

import httpx
import pytest
from pacing_fakes import SECRET_PASSWORD, FakeClock, Recorder

from pitwall.openf1.auth import OpenF1Credentials
from pitwall.openf1.client import DEFAULT_TOKEN_LIFETIME_S, MAX_TOKEN_LIFETIME_S, OpenF1Client, _token_lifetime
from pitwall.openf1.pacer import RequestPacer

CREDS = OpenF1Credentials(username="me", password=SECRET_PASSWORD)
TOKEN = "tok-for-lifetime"  # noqa: S105 - made-up test value

# (JSON text of expires_in, expected lifetime in seconds)
CASES = [
    ("3600", 3600),
    ('"3600"', 3600),
    ('" 3600 "', 3600),
    ("1", 1),
    ("86400", 86400),
    ('"86400"', 86400),
    ("86401", 3600),
    ('"86401"', 3600),
    ("0", 3600),
    ("-1", 3600),
    ('"0"', 3600),
    ('"-5"', 3600),
    ('"1e3"', 3600),
    ('"abc"', 3600),
    ('""', 3600),
    ('"1234567"', 3600),
    (json.dumps("\uff19\uff19"), 3600),
    ("3600.5", 3600),
    ("1e999", 3600),
    ("NaN", 3600),
    ("true", 3600),
    ("null", 3600),
    ("[1]", 3600),
    ('{"a": 1}', 3600),
    (json.dumps("9" * 5000), 3600),
    ("9" + "0" * 399, 3600),
]


def _renew_after(lifetime: int) -> float:
    return lifetime - min(300.0, lifetime / 2)


def test_the_limits_are_pinned():
    assert MAX_TOKEN_LIFETIME_S == 86400
    assert DEFAULT_TOKEN_LIFETIME_S == 3600


@pytest.mark.parametrize(("text", "expected"), CASES)
def test_lifetime_function_follows_the_range_rule(text, expected):
    assert _token_lifetime(json.loads(text)) == expected


def _recorder(clock: FakeClock, expires_text: str) -> Recorder:
    body = f'{{"access_token": "{TOKEN}", "token_type": "bearer", "expires_in": {expires_text}}}'.encode()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, content=body, headers={"content-type": "application/json"})
        return httpx.Response(200, json=[])

    return Recorder(handler, clock)


async def _posts_after(expires_text: str, later: float) -> int:
    """Log in at clock 0, move the clock to `later`, send one more request. Return the POST count."""
    clock = FakeClock()
    rec = _recorder(clock, expires_text)
    client = OpenF1Client(
        transport=rec.transport, sleep=clock.sleep, credentials=CREDS, pacer=RequestPacer(clock=clock)
    )
    async with client:
        await client.get_sessions("latest")
        clock.now = later
        await client.get_drivers(1)
    return len(rec.posts)


@pytest.mark.parametrize(("text", "expected"), CASES)
async def test_client_renews_at_the_pinned_second_and_never_raises(text, expected):
    renew_at = _renew_after(expected)

    before = await _posts_after(text, renew_at - 0.01)
    at = await _posts_after(text, renew_at)

    assert (before, at) == (1, 2)
