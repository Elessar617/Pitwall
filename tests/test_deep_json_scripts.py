"""A JSON body that nests too deeply, or is not UTF-8, never leaves the probe tools as a raw error."""

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import schedule_live_probe as slp
from conftest import wrap_transport
from live_probe import Ledger, RecordingTransport, read_ledger

# 200000 levels is far past the recursion limit of CPython, so json fails before it reaches the end.
DEEP = b"[" * 200000
BAD_UTF8 = b"\xff\xfe["
NOW = datetime(2026, 5, 24, 20, 32, 35, tzinfo=UTC)
BODIES = {"deep": DEEP, "bad_utf8": BAD_UTF8}


@pytest.mark.parametrize("body", list(BODIES.values()), ids=list(BODIES))
async def test_the_ledger_logs_a_body_that_is_not_readable_json_as_not_json_and_the_app_gets_its_answer(
    body, tmp_path: Path
):
    path = tmp_path / "ledger.jsonl"
    transport = RecordingTransport(
        wrap_transport(lambda request: httpx.Response(200, content=body)), Ledger(path), lambda: NOW
    )

    async with httpx.AsyncClient(transport=transport) as client:
        response = await client.get("https://api.openf1.org/v1/position")

    records = [r for r in read_ledger(path) if r.get("path") == "/v1/position"]
    assert (response.status_code, response.content) == (200, body)
    assert [r["detail"] for r in records] == ["the response body is not JSON"]


@pytest.mark.parametrize("body", list(BODIES.values()), ids=list(BODIES))
def test_the_scheduler_rejects_a_session_list_that_is_not_readable_json_with_a_fetch_error(body):
    transport = wrap_transport(lambda request: httpx.Response(200, content=body))

    with pytest.raises(slp.FetchError) as info:
        slp.fetch_sessions(2026, transport)

    assert str(info.value).startswith("OpenF1 sent an unusable session list: ")
