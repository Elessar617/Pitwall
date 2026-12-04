"""A bad session row from OpenF1 gives the scheduler a short error."""

import dataclasses
import gzip
import json
from datetime import datetime
from pathlib import Path

import httpx
import pytest
import schedule_live_probe as slp
from test_schedule_live_probe import World

DEEP_LEVELS = 9000
PREFIX = "OpenF1 sent an unusable session list: "
MAX_TEXT = 400
# Each row nests one field 9000 levels, so the value of that field is far over the text limit.
DEEP = "[" * DEEP_LEVELS + "]" * DEEP_LEVELS


def row_with(field: str) -> bytes:
    fields = {
        "session_key": "1",
        "meeting_key": "2",
        "session_name": '"Practice 1"',
        "date_start": '"2026-12-04T09:30:00+00:00"',
        "date_end": '"2026-12-04T10:30:00+00:00"',
    }
    fields[field] = DEEP
    body = ", ".join(f'"{name}": {value}' for name, value in fields.items())
    return f"[{{{body}}}]".encode()


@pytest.mark.parametrize("field", ["session_key", "session_name", "date_start"])
def test_a_bad_session_row_gives_a_short_fetch_error(field: str) -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=row_with(field)))

    with pytest.raises(slp.FetchError) as raised:
        slp.fetch_sessions(2026, transport)

    assert str(raised.value).startswith(PREFIX)
    assert len(str(raised.value)) <= MAX_TEXT


# The four dates of a session that fetch_sessions once returned and session_job could not turn into UTC.
M13_ROWS = [
    ("9999-12-31T23:00:00-05:00", "9999-12-31T23:30:00-05:00"),
    ("9999-12-31T22:00:00+00:00", "9999-12-31T23:30:00+00:00"),
    ("0001-01-01T00:00:00+00:00", "0001-01-01T01:00:00+00:00"),
    ("0001-01-01T00:30:00+05:00", "0001-01-01T01:30:00+05:00"),
]
# The two dates at the limits of the OpenF1 date check.
EDGE_ROWS = [
    ("1950-01-01T00:00:00+14:00", "1950-01-01T01:00:00+14:00"),
    ("2100-12-31T22:00:00-12:00", "2100-12-31T23:59:59-12:00"),
]
NORMAL_ROW = ("2026-12-04T09:30:00+00:00", "2026-12-04T10:30:00+00:00")


def transport_for(rows: list[tuple[str, str]]) -> httpx.MockTransport:
    body = [
        {"session_key": n, "meeting_key": 2, "session_name": "Race", "date_start": start, "date_end": end}
        for n, (start, end) in enumerate(rows, start=1)
    ]
    return httpx.MockTransport(lambda request: httpx.Response(200, content=json.dumps(body).encode()))


@pytest.mark.parametrize(("start", "end"), M13_ROWS)
def test_a_session_date_that_cannot_become_utc_is_a_fetch_error(start, end):
    with pytest.raises(slp.FetchError) as raised:
        slp.fetch_sessions(2026, transport_for([(start, end)]))

    assert str(raised.value) == f"{PREFIX}Malformed datetime for field 'date_start': {start}"


@pytest.mark.parametrize(("start", "end"), M13_ROWS)
def test_install_exits_4_and_installs_no_job_for_such_a_list(tmp_path: Path, capsys, start, end):
    world = World(tmp_path)
    transport = transport_for([(start, end)])
    world.env = dataclasses.replace(world.env, fetch=lambda year: slp.fetch_sessions(year, transport))

    code = world.run("install")

    assert code == 4
    assert capsys.readouterr().err.startswith("schedule_live_probe: " + PREFIX)
    assert world.plists() == []
    assert world.launchctl.calls == []


def test_every_returned_session_survives_session_job():
    sessions = slp.fetch_sessions(2026, transport_for([NORMAL_ROW, *EDGE_ROWS]))

    jobs = [slp.session_job(session, "free") for session in sessions]

    assert len(jobs) == 3
    assert all(isinstance(job.fire_at, datetime) and job.fire_at.tzinfo is not None for job in jobs)


def test_a_session_list_with_two_gzip_layers_is_a_fetch_error():
    body = gzip.compress(gzip.compress(b"[]"))
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, headers={"content-encoding": "gzip, gzip"}, content=body)
    )

    with pytest.raises(slp.FetchError, match=r"^cannot reach OpenF1: the answer has a content encoding"):
        slp.fetch_sessions(2026, transport)


def test_the_session_list_request_asks_for_gzip_and_deflate_only(monkeypatch) -> None:
    # The default header of httpx offers more codings when their packages are installed. The longer value stands for that.
    monkeypatch.setattr(httpx._client, "ACCEPT_ENCODING", "gzip, deflate, br, zstd")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["accept-encoding"])
        return httpx.Response(200, content=b"[]")

    slp.fetch_sessions(2026, httpx.MockTransport(handler))

    assert seen == ["gzip, deflate"]
