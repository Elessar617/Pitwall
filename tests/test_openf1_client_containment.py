"""AC-36: no unexpected exception leaves a request raw. The client maps it to an OpenF1Error."""

import asyncio
import traceback

import httpx
import pytest
from pacing_fakes import SECRET_PASSWORD, FakeClock, Recorder, token_answer

from pitwall.openf1.auth import OpenF1Credentials
from pitwall.openf1.client import OpenF1Client
from pitwall.openf1.errors import OpenF1HttpError, OpenF1NetworkError, OpenF1UnexpectedError
from pitwall.openf1.pacer import RequestPacer

CREDS = OpenF1Credentials(username="me", password=SECRET_PASSWORD)
FOREIGN_DIRECTORIES = {"httpx", "httpcore", "h11"}
WHERES = ["post", "get"]
BAD_PASSWORD = "pw-SECRET-1\udcff"  # noqa: S105 - made-up test value


def _raiser(where: str, make_error):
    """A handler that raises on the POST or on the GET and answers the other one."""

    def handler(request: httpx.Request) -> httpx.Response:
        if (request.method == "POST") == (where == "post"):
            raise make_error()
        if request.method == "POST":
            return token_answer()
        return httpx.Response(200, json=[])

    return handler


def _client(rec: Recorder, clock: FakeClock, creds: OpenF1Credentials = CREDS) -> OpenF1Client:
    return OpenF1Client(transport=rec.transport, sleep=clock.sleep, credentials=creds, pacer=RequestPacer(clock=clock))


async def _failure(where: str, make_error) -> BaseException:
    clock = FakeClock()
    rec = Recorder(_raiser(where, make_error), clock)
    async with _client(rec, clock) as client:
        try:
            await client.get_sessions("latest")
        except Exception as exc:
            return exc
    pytest.fail("no error raised")


def _directories(exc: BaseException) -> set[str]:
    parts: set[str] = set()
    for frame in traceback.extract_tb(exc.__traceback__):
        parts.update(frame.filename.split("/"))
    return parts


@pytest.mark.parametrize("where", WHERES)
async def test_a_runtime_error_becomes_an_unexpected_error_with_only_the_class_name(where):
    error = await _failure(where, lambda: RuntimeError(SECRET_PASSWORD))

    assert isinstance(error, OpenF1UnexpectedError)
    assert not isinstance(error, OpenF1HttpError)
    assert str(error) == "OpenF1 request failed unexpectedly (RuntimeError)"
    assert (error.__cause__, error.__context__) == (None, None)
    assert SECRET_PASSWORD not in f"{error!s}{error!r}{error.args!r}"
    assert not _directories(error) & FOREIGN_DIRECTORIES


async def test_a_value_that_cannot_be_encoded_fails_inside_httpx_and_is_contained():
    clock = FakeClock()
    rec = Recorder(lambda request: token_answer(), clock)
    creds = OpenF1Credentials(username="me", password=BAD_PASSWORD)
    async with _client(rec, clock, creds) as client:
        with pytest.raises(OpenF1UnexpectedError) as info:
            await client.get_sessions("latest")

    error = info.value
    assert str(error) == "OpenF1 request failed unexpectedly (UnicodeEncodeError)"
    assert (error.__cause__, error.__context__) == (None, None)
    assert "SECRET-1" not in f"{error!s}{error!r}{error.args!r}"
    assert not _directories(error) & FOREIGN_DIRECTORIES
    assert rec.requests == []


async def test_an_encode_error_from_the_transport_on_the_get_is_contained():
    error = await _failure("get", lambda: UnicodeEncodeError("utf-8", "\udcff", 0, 1, "surrogates not allowed"))

    assert str(error) == "OpenF1 request failed unexpectedly (UnicodeEncodeError)"
    assert (error.__cause__, error.__context__) == (None, None)


@pytest.mark.parametrize("where", WHERES)
async def test_a_connect_error_becomes_a_network_error_with_no_cause_and_no_context(where):
    error = await _failure(where, lambda: httpx.ConnectError("refused"))

    assert isinstance(error, OpenF1NetworkError)
    assert str(error) == "Transport error communicating with OpenF1 API: refused"
    assert (error.__cause__, error.__context__) == (None, None)
    assert not _directories(error) & FOREIGN_DIRECTORIES


@pytest.mark.parametrize("where", WHERES)
async def test_a_cancel_still_propagates_records_the_end_and_frees_the_lock(where):
    clock = FakeClock()
    cancel = [True]

    def handler(request: httpx.Request) -> httpx.Response:
        if cancel[0] and (request.method == "POST") == (where == "post"):
            raise asyncio.CancelledError
        if request.method == "POST":
            return token_answer()
        return httpx.Response(200, json=[])

    rec = Recorder(handler, clock)
    pacer = RequestPacer(clock=clock)
    client = OpenF1Client(transport=rec.transport, sleep=clock.sleep, credentials=CREDS, pacer=pacer)
    async with client:
        with pytest.raises(asyncio.CancelledError):
            await client.get_sessions("latest")
        recorded = len(pacer.history)
        cancel[0] = False
        await asyncio.wait_for(client.get_sessions("latest"), timeout=5)

    assert recorded >= 1
