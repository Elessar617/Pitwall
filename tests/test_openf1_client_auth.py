import asyncio
import json
from urllib.parse import parse_qs

import httpx
import pytest
from conftest import wrap_transport
from pacing_fakes import (
    CONNECTION_REFUSED,
    NO_ROUTE,
    SECRET_PASSWORD,
    SECRET_TOKEN,
    TOKEN_URL,
    FakeClock,
    Recorder,
    data_or_token,
    token_answer,
)

from pitwall.openf1.auth import OpenF1Credentials
from pitwall.openf1.client import TOKEN_URL as CLIENT_TOKEN_URL
from pitwall.openf1.client import OpenF1Client
from pitwall.openf1.errors import (
    OpenF1AccessDeniedError,
    OpenF1LoginError,
    OpenF1NetworkError,
    OpenF1RateLimitedError,
)
from pitwall.openf1.pacer import RequestPacer

CREDS = OpenF1Credentials(username="me", password=SECRET_PASSWORD)
SESSIONS_URL = "https://api.openf1.org/v1/sessions?session_key=latest"


def make_client(recorder: Recorder, clock: FakeClock, creds: OpenF1Credentials | None = CREDS) -> OpenF1Client:
    return OpenF1Client(
        transport=recorder.transport,
        sleep=clock.sleep,
        credentials=creds,
        pacer=RequestPacer(clock=clock),
    )


def test_token_url_is_the_openf1_token_endpoint():
    assert CLIENT_TOKEN_URL == "https://api.openf1.org/token" == TOKEN_URL  # noqa: S105 - an address, not a secret


async def test_first_request_is_the_login_post_with_a_form_body_and_no_authorization():
    clock = FakeClock()
    rec = Recorder(data_or_token(), clock)

    async with make_client(rec, clock) as client:
        await client.get_sessions("latest")

    post = rec.requests[0]
    assert (post.method, str(post.url)) == ("POST", TOKEN_URL)
    assert parse_qs(post.content.decode()) == {"username": ["me"], "password": [SECRET_PASSWORD]}
    assert post.headers["content-type"] == "application/x-www-form-urlencoded"
    assert "authorization" not in post.headers


async def test_data_requests_carry_the_bearer_token_and_the_url_is_unchanged():
    clock = FakeClock()
    rec = Recorder(data_or_token(), clock)

    async with make_client(rec, clock) as client:
        await client.get_sessions("latest")
        await client.get_drivers(1)

    assert [r.method for r in rec.requests] == ["POST", "GET", "GET"]
    assert str(rec.requests[1].url) == SESSIONS_URL
    assert [r.headers["authorization"] for r in rec.gets] == [f"Bearer {SECRET_TOKEN}"] * 2


async def test_without_credentials_no_post_and_no_authorization_header():
    clock = FakeClock()
    rec = Recorder(data_or_token(), clock)

    async with make_client(rec, clock, creds=None) as client:
        await client.get_sessions("latest")
        await client.get_laps(1)

    assert rec.posts == []
    assert all("authorization" not in r.headers for r in rec.requests)
    assert str(rec.requests[0].url) == SESSIONS_URL


async def test_concurrent_first_requests_log_in_once():
    clock = FakeClock()
    rec = Recorder(data_or_token(), clock)

    async with make_client(rec, clock) as client:
        await asyncio.gather(client.get_laps(1), client.get_pit(1))

    assert len(rec.posts) == 1


@pytest.mark.parametrize(
    ("answer", "renew_at"),
    [
        ({"expires_in": "3600"}, 3300.0),
        ({"expires_in": 3600}, 3300.0),
        ({"expires_in": "200"}, 100.0),
        ({"expires_in": "1000"}, 700.0),
        ({}, 3300.0),
        ({"expires_in": "abc"}, 3300.0),
        ({"expires_in": "0"}, 3300.0),
        ({"expires_in": "-5"}, 3300.0),
        ({"expires_in": 1.5}, 3300.0),
        ({"expires_in": True}, 3300.0),
    ],
)
async def test_token_renews_at_lifetime_minus_margin(answer, renew_at):
    clock = FakeClock()
    body = {"access_token": "T1", "token_type": "bearer", **answer}
    rec = Recorder(
        lambda r: httpx.Response(200, json=body) if r.method == "POST" else httpx.Response(200, json=[]), clock
    )

    async with make_client(rec, clock) as client:
        await client.get_sessions("latest")
        clock.now = renew_at - 1
        await client.get_sessions("latest")
        assert len(rec.posts) == 1
        clock.now = renew_at
        await client.get_sessions("latest")

    assert len(rec.posts) == 2


async def test_renewed_token_is_used_after_the_renewal_time():
    clock = FakeClock()
    tokens = iter(["T1", "T2"])
    rec = Recorder(lambda r: token_answer(next(tokens)) if r.method == "POST" else httpx.Response(200, json=[]), clock)

    async with make_client(rec, clock) as client:
        await client.get_sessions("latest")
        clock.now = 3300.0
        await client.get_sessions("latest")

    assert [r.headers["authorization"] for r in rec.gets] == ["Bearer T1", "Bearer T2"]


async def test_a_401_with_credentials_renews_once_and_sends_again():
    clock = FakeClock()
    tokens = iter(["T1", "T2"])
    gets = iter([401, 200])

    def handler(request):
        if request.method == "POST":
            return token_answer(next(tokens))
        return httpx.Response(next(gets), json=[])

    rec = Recorder(handler, clock)

    async with make_client(rec, clock) as client:
        assert await client.get_laps(1) == []

    assert [r.method for r in rec.requests] == ["POST", "GET", "POST", "GET"]
    assert rec.gets[0].url == rec.gets[1].url
    assert rec.gets[1].headers["authorization"] == "Bearer T2"


async def test_two_401_answers_raise_access_denied_without_a_third_send():
    clock = FakeClock()
    rec = Recorder(lambda r: token_answer() if r.method == "POST" else httpx.Response(401, json={}), clock)

    async with make_client(rec, clock) as client:
        with pytest.raises(OpenF1AccessDeniedError) as caught:
            await client.get_laps(1)

    assert caught.value.status == 401
    assert [r.method for r in rec.requests] == ["POST", "GET", "POST", "GET"]


async def test_a_401_without_credentials_raises_access_denied_with_no_post():
    clock = FakeClock()
    rec = Recorder(lambda r: httpx.Response(401, json={}), clock)

    async with make_client(rec, clock, creds=None) as client:
        with pytest.raises(OpenF1AccessDeniedError) as caught:
            await client.get_laps(1)

    assert str(caught.value) == "OpenF1 refused access (HTTP 401)"
    assert rec.posts == []
    assert len(rec.requests) == 1


@pytest.mark.parametrize("creds", [CREDS, None])
async def test_a_403_never_makes_a_post_after_the_login(creds):
    clock = FakeClock()
    rec = Recorder(lambda r: token_answer() if r.method == "POST" else httpx.Response(403, json={}), clock)

    async with make_client(rec, clock, creds) as client:
        with pytest.raises(OpenF1AccessDeniedError) as caught:
            await client.get_laps(1)

    assert caught.value.status == 403
    assert len(rec.posts) == (1 if creds else 0)
    assert len(rec.gets) == 1


async def test_the_429_retry_budget_is_independent_of_the_401_resend():
    clock = FakeClock()
    gets = iter([429, 401, 200])

    def handler(request):
        if request.method == "POST":
            return token_answer()
        return httpx.Response(next(gets), json=[])

    rec = Recorder(handler, clock)

    async with make_client(rec, clock) as client:
        assert await client.get_laps(1) == []

    assert [r.method for r in rec.requests] == ["POST", "GET", "GET", "POST", "GET"]


@pytest.mark.parametrize("status", [401, 403, 429, 500])
async def test_a_failed_login_raises_login_error_and_sends_no_data_request(status):
    clock = FakeClock()
    rec = Recorder(lambda r: httpx.Response(status, json={"detail": "x"}), clock)

    async with make_client(rec, clock) as client:
        with pytest.raises(OpenF1LoginError) as caught:
            await client.get_sessions("latest")

    assert caught.value.status == status
    assert [r.method for r in rec.requests] == ["POST"]


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[1, 2]",
        b'"text"',
        b"{}",
        b'{"access_token": ""}',
        b'{"access_token": 5}',
        b'{"access_token": null}',
    ],
)
async def test_a_200_login_answer_without_a_usable_token_raises_login_error_200(body):
    clock = FakeClock()
    rec = Recorder(lambda r: httpx.Response(200, content=body), clock)

    async with make_client(rec, clock) as client:
        with pytest.raises(OpenF1LoginError) as caught:
            await client.get_sessions("latest")

    assert caught.value.status == 200
    assert caught.value.rejected is False
    assert [r.method for r in rec.requests] == ["POST"]


async def test_a_transport_error_on_the_login_post_raises_network_error():
    clock = FakeClock()

    def handler(request):
        raise httpx.ConnectError(NO_ROUTE)

    rec = Recorder(handler, clock)

    async with make_client(rec, clock) as client:
        with pytest.raises(OpenF1NetworkError):
            await client.get_sessions("latest")

    assert [r.method for r in rec.requests] == ["POST"]


def _failed_login(clock):
    body = {"detail": f"bad {SECRET_PASSWORD} {SECRET_TOKEN}"}
    return Recorder(lambda r: httpx.Response(500, json=body), clock)


def _refused(clock):
    body = {"detail": f"bad {SECRET_PASSWORD} {SECRET_TOKEN}"}
    return Recorder(lambda r: token_answer() if r.method == "POST" else httpx.Response(403, json=body), clock)


def _post_transport_error(clock):
    def handler(request):
        raise httpx.ConnectError(CONNECTION_REFUSED)

    return Recorder(handler, clock)


def _exhausted(clock):
    body = {"detail": f"slow {SECRET_PASSWORD} {SECRET_TOKEN}"}
    return Recorder(lambda r: token_answer() if r.method == "POST" else httpx.Response(429, json=body), clock)


@pytest.mark.parametrize("scenario", [_failed_login, _refused, _post_transport_error, _exhausted])
async def test_no_secret_reaches_an_exception_a_repr_or_the_client(scenario):
    clock = FakeClock()
    rec = scenario(clock)

    async with make_client(rec, clock) as client:
        with pytest.raises(
            (OpenF1LoginError, OpenF1AccessDeniedError, OpenF1NetworkError, OpenF1RateLimitedError)
        ) as caught:
            await client.get_sessions("latest")
        surfaces = [str(caught.value), repr(caught.value), repr(CREDS), str(CREDS), repr(client)]
        if caught.value.__cause__ is not None:
            surfaces += [str(caught.value.__cause__), repr(caught.value.__cause__)]

    joined = json.dumps(surfaces)
    assert SECRET_PASSWORD not in joined
    assert SECRET_TOKEN not in joined


async def test_two_requests_refused_with_one_old_token_renew_it_once():
    clock = FakeClock()
    tokens = iter(["T1", "T2", "T3"])
    seen: list[tuple[str, str | None]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization")
        seen.append((request.method, auth))
        for _ in range(3):
            await asyncio.sleep(0)
        if request.method == "POST":
            return token_answer(next(tokens))
        return httpx.Response(200 if auth != "Bearer T1" else 401, json=[])

    client = OpenF1Client(
        transport=wrap_transport(handler),
        sleep=clock.sleep,
        credentials=CREDS,
        pacer=RequestPacer(clock=clock),
    )
    async with client:
        await asyncio.gather(client.get_laps(1), client.get_pit(1))

    assert [m for m, _ in seen].count("POST") == 2
    assert ("GET", "Bearer T3") not in seen
