"""A JSON answer that nests too deeply, or is not UTF-8, ends in a typed error and never in a raw one."""

import httpx
import pytest
from conftest import wrap_transport
from pacing_fakes import SECRET_PASSWORD, FakeClock, Recorder

from pitwall.api.jolpica import JolpicaClient
from pitwall.errors import DataParseError
from pitwall.openf1.auth import OpenF1Credentials
from pitwall.openf1.client import OpenF1Client
from pitwall.openf1.errors import OpenF1DataError, OpenF1Error, OpenF1LoginError
from pitwall.openf1.pacer import RequestPacer

# 200000 levels is far past the recursion limit of CPython, so json fails before it reaches the end.
DEEP = b"[" * 200000
DEEP_OBJ = b'{"a":' * 200000
BAD_UTF8 = b"\xff\xfe["
CREDS = OpenF1Credentials(username="me", password=SECRET_PASSWORD)
BODIES = {"deep": DEEP, "deep_obj": DEEP_OBJ, "bad_utf8": BAD_UTF8}


def _client(rec: Recorder, clock: FakeClock, creds: OpenF1Credentials | None = CREDS) -> OpenF1Client:
    return OpenF1Client(transport=rec.transport, sleep=clock.sleep, credentials=creds, pacer=RequestPacer(clock=clock))


@pytest.mark.parametrize("body", list(BODIES.values()), ids=list(BODIES))
async def test_a_token_answer_that_is_not_readable_json_is_a_failed_login(body):
    clock = FakeClock()
    rec = Recorder(lambda request: httpx.Response(200, content=body), clock)

    async with _client(rec, clock) as client:
        with pytest.raises(OpenF1LoginError) as info:
            await client.get_sessions("latest")

    assert str(info.value) == "OpenF1 login failed (HTTP 200)"
    assert info.value.status == 200
    assert not info.value.rejected
    assert (info.value.__cause__, info.value.__context__) == (None, None)
    assert [r.method for r in rec.requests] == ["POST"]


def _token_or_body(body: bytes):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, json={"access_token": "tok-first", "expires_in": 3600})
        return httpx.Response(200, content=body)

    return handler


@pytest.mark.parametrize("body", list(BODIES.values()), ids=list(BODIES))
@pytest.mark.parametrize(
    ("method", "args", "endpoint"), [("get_sessions", ("latest",), "sessions"), ("get_drivers", (1,), "drivers")]
)
async def test_a_data_answer_that_is_not_readable_json_is_an_openf1_data_error(body, method, args, endpoint):
    clock = FakeClock()
    rec = Recorder(_token_or_body(body), clock)

    async with _client(rec, clock) as client:
        with pytest.raises(OpenF1DataError) as info:
            await getattr(client, method)(*args)

    assert str(info.value) == f"Non-JSON response body from {endpoint}"
    assert isinstance(info.value, OpenF1Error)
    assert isinstance(info.value, DataParseError)
    assert [r.method for r in rec.requests] == ["POST", "GET"]


@pytest.mark.parametrize("body", list(BODIES.values()), ids=list(BODIES))
async def test_a_data_answer_that_is_not_readable_json_is_not_retried_without_credentials(body):
    clock = FakeClock()
    rec = Recorder(lambda request: httpx.Response(200, content=body), clock)

    async with _client(rec, clock, creds=None) as client:
        with pytest.raises(OpenF1DataError) as info:
            await client.get_sessions("latest")

    assert str(info.value) == "Non-JSON response body from sessions"
    assert [r.method for r in rec.requests] == ["GET"]
    assert "authorization" not in rec.requests[0].headers


async def _jolpica_error_text(content: bytes) -> str:
    transport = wrap_transport(lambda request: httpx.Response(200, content=content))
    async with JolpicaClient(transport=transport) as client:
        with pytest.raises(DataParseError) as info:
            await client.get_races(season=2026)
    return str(info.value)


@pytest.mark.parametrize("body", [DEEP, BAD_UTF8], ids=["deep", "bad_utf8"])
async def test_a_jolpica_body_that_is_not_readable_json_gives_the_text_of_a_body_that_is_not_json(body):
    expected = await _jolpica_error_text(b"Not JSON content")

    assert await _jolpica_error_text(body) == expected


NO_CAUSE_BODIES = {**BODIES, "not_json": b"not json"}


@pytest.mark.parametrize("creds", [CREDS, None], ids=["with_credentials", "without_credentials"])
@pytest.mark.parametrize("body", list(NO_CAUSE_BODIES.values()), ids=list(NO_CAUSE_BODIES))
async def test_a_data_answer_that_is_not_readable_json_has_no_cause_and_no_context(body, creds):
    clock = FakeClock()
    rec = Recorder(_token_or_body(body), clock)

    async with _client(rec, clock, creds=creds) as client:
        with pytest.raises(OpenF1DataError) as info:
            await client.get_sessions("latest")

    assert str(info.value) == "Non-JSON response body from sessions"
    assert (info.value.__cause__, info.value.__context__) == (None, None)
