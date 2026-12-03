"""A JSON answer that nests too deeply, or is not UTF-8, ends in a typed error and never in a raw one."""

import httpx
import pytest
from pacing_fakes import SECRET_PASSWORD, FakeClock, Recorder

from pitwall.openf1.auth import OpenF1Credentials
from pitwall.openf1.client import OpenF1Client
from pitwall.openf1.errors import OpenF1LoginError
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
