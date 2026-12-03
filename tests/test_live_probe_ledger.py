"""Behavior tests for the probe ledger and the recording transport (scripts/live_probe_ledger.py)."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import wrap_transport
from live_probe import DETAIL_LIMIT, MAX_RECORDS, Ledger, RecordingTransport, read_ledger
from live_probe_ledger import clean_text

NOW = datetime(2026, 5, 24, 20, 32, 35, tzinfo=UTC)
SESSION = {"session_key": 11291, "session_name": "Race"}


def recorder(handler, tmp_path: Path) -> tuple[RecordingTransport, Ledger]:
    ledger = Ledger(tmp_path / "ledger.jsonl")
    return RecordingTransport(wrap_transport(handler), ledger, lambda: NOW), ledger


async def get(transport: RecordingTransport, url: str, **kwargs: Any) -> httpx.Response:
    async with httpx.AsyncClient(transport=transport) as client:
        return await client.get(url, **kwargs)


# --- P8: the ledger bound -------------------------------------------------------


def test_ledger_limit_defaults_to_one_hundred_thousand_records(tmp_path):
    assert MAX_RECORDS == 100_000
    assert Ledger(tmp_path / "ledger.jsonl").limit == MAX_RECORDS


def test_ledger_appends_one_final_ledger_full_event_at_the_limit_and_drops_later_records(tmp_path):
    ledger = Ledger(tmp_path / "ledger.jsonl", limit=3)

    for number in range(6):
        ledger.add({"kind": "event", "name": f"event-{number}", "ts": NOW.isoformat()})

    assert ledger.full is True
    assert [r["name"] for r in ledger.records] == ["event-0", "event-1", "event-2", "ledger_full"]
    assert ledger.records[-1]["kind"] == "event"
    assert ledger.records[-1]["limit"] == 3
    assert read_ledger(tmp_path / "ledger.jsonl") == ledger.records


def test_ledger_is_not_full_below_the_limit(tmp_path):
    ledger = Ledger(tmp_path / "ledger.jsonl", limit=3)

    ledger.add({"kind": "event", "name": "one"})
    ledger.add({"kind": "event", "name": "two"})

    assert ledger.full is False
    assert len(ledger.records) == 2


# --- P9: reading a ledger ---------------------------------------------------------


def write_lines(path: Path, *lines: str) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_read_ledger_skips_a_last_line_cut_by_a_kill_and_warns_once(tmp_path, capsys):
    path = write_lines(tmp_path / "ledger.jsonl", '{"kind": "event"}', '{"kind": "sam')

    records = read_ledger(path)

    assert records == [{"kind": "event"}]
    warnings = capsys.readouterr().err.splitlines()
    assert len(warnings) == 1
    assert "ledger.jsonl" in warnings[0]
    assert "not valid JSON" in warnings[0]


def test_read_ledger_names_an_invalid_line_that_is_not_the_last(tmp_path):
    path = write_lines(tmp_path / "ledger.jsonl", '{"kind": "event"}', "{broken", '{"kind": "event"}')

    with pytest.raises(ValueError, match=r"ledger\.jsonl:2"):
        read_ledger(path)


@pytest.mark.parametrize("line", ["[1, 2]", '"text"', "42", "null"])
def test_read_ledger_rejects_a_valid_json_line_that_is_not_an_object(tmp_path, line):
    path = write_lines(tmp_path / "ledger.jsonl", '{"kind": "event"}', line)

    with pytest.raises(ValueError, match=r"ledger\.jsonl:2"):
        read_ledger(path)


def test_read_ledger_rejects_a_non_object_line_in_the_middle(tmp_path):
    path = write_lines(tmp_path / "ledger.jsonl", "[1]", '{"kind": "event"}')

    with pytest.raises(ValueError, match=r"ledger\.jsonl:1"):
        read_ledger(path)


# --- P7: token paths -------------------------------------------------------------


@pytest.mark.parametrize("path", ["/token", "/v1/token", "/token/", "/TOKEN"])
async def test_a_token_path_never_stores_a_body_detail(tmp_path, path):
    transport, ledger = recorder(lambda request: httpx.Response(401, json={"detail": "SECRET-BODY"}), tmp_path)

    await get(transport, f"https://api.openf1.org{path}")

    assert ledger.records[0]["status"] == 401
    assert ledger.records[0]["detail"] is None
    assert "SECRET-BODY" not in (tmp_path / "ledger.jsonl").read_text(encoding="utf-8")


async def test_an_answer_from_a_token_path_does_not_clear_the_denied_since_time(tmp_path):
    answers = iter([401, 200, 401, 200])
    transport, _ledger = recorder(lambda request: httpx.Response(next(answers), json=[]), tmp_path)

    await get(transport, "https://api.openf1.org/v1/position")
    assert transport.denied_since == NOW
    await get(transport, "https://api.openf1.org/token")
    assert transport.denied_since == NOW
    await get(transport, "https://api.openf1.org/v1/position")
    await get(transport, "https://api.openf1.org/v1/token/")

    assert transport.denied_since == NOW


async def test_a_refused_token_answer_does_not_start_the_denied_since_time(tmp_path):
    transport, _ledger = recorder(lambda request: httpx.Response(401, json={}), tmp_path)

    await get(transport, "https://api.openf1.org/token")

    assert transport.denied_since is None


async def test_a_non_token_answer_still_clears_the_denied_since_time(tmp_path):
    answers = iter([401, 200])
    transport, _ledger = recorder(lambda request: httpx.Response(next(answers), json=[]), tmp_path)

    await get(transport, "https://api.openf1.org/v1/position")
    await get(transport, "https://api.openf1.org/v1/position")

    assert transport.denied_since is None


# --- P7: query redaction ----------------------------------------------------------


async def test_the_query_redacts_the_value_of_a_secret_looking_parameter(tmp_path):
    transport, ledger = recorder(lambda request: httpx.Response(200, json=[]), tmp_path)
    query = "api_key=A1&Access_Token=A2&client_secret=A3&password=A4&Authorization=A5&signature=A6&driver_number=44"

    await get(transport, f"https://api.openf1.org/v1/position?{query}")

    recorded = ledger.records[0]["query"]
    assert recorded == (
        "api_key=[REDACTED]&Access_Token=[REDACTED]&client_secret=[REDACTED]&password=[REDACTED]"
        "&Authorization=[REDACTED]&signature=[REDACTED]&driver_number=44"
    )
    written = (tmp_path / "ledger.jsonl").read_text(encoding="utf-8")
    assert not any(secret in written for secret in ("A1", "A2", "A3", "A4", "A5", "A6"))


async def test_the_query_keeps_the_session_and_meeting_keys_and_the_date_filter(tmp_path):
    transport, ledger = recorder(lambda request: httpx.Response(200, json=[]), tmp_path)
    url = "https://api.openf1.org/v1/position?session_key=11291&meeting_key=1285&date%3E2026-05-24T20:00:00"

    await get(transport, url)

    assert ledger.records[0]["query"] == "session_key=11291&meeting_key=1285&date%3E2026-05-24T20:00:00"


async def test_a_token_path_query_is_redacted_too(tmp_path):
    transport, ledger = recorder(lambda request: httpx.Response(200, json={}), tmp_path)

    await get(transport, "https://api.openf1.org/token?secret=ABC&grant=x")

    assert ledger.records[0]["query"] == "secret=[REDACTED]&grant=x"


# --- P7: the stored body detail ---------------------------------------------------


async def test_a_refused_body_detail_has_control_characters_replaced_by_spaces(tmp_path):
    body = b"line one\nline two\x1b[31m\ttabbed\r\x00end"
    transport, ledger = recorder(lambda request: httpx.Response(401, content=body), tmp_path)

    await get(transport, "https://api.openf1.org/v1/position")

    detail = ledger.records[0]["detail"]
    assert detail == "line one line two [31m tabbed  end"
    assert all(char.isprintable() for char in detail)


async def test_a_refused_body_detail_stays_capped_after_cleaning(tmp_path):
    transport, ledger = recorder(lambda request: httpx.Response(500, content=b"a\n" * 1000), tmp_path)

    await get(transport, "https://api.openf1.org/v1/position")

    assert len(ledger.records[0]["detail"]) == DETAIL_LIMIT


# --- P11: session metadata ---------------------------------------------------------


async def test_session_metadata_keeps_only_scalar_values(tmp_path):
    session = {
        **SESSION,
        "meeting_key": {"nested": "object"},
        "date_start": ["a", "list"],
        "circuit_short_name": None,
        "location": True,
        "date_end": 2.5,
    }
    transport, ledger = recorder(lambda request: httpx.Response(200, json=[session]), tmp_path)

    await get(transport, "https://api.openf1.org/v1/sessions?session_key=latest")

    meta = ledger.records[0]["session"]
    assert meta["session_key"] == 11291
    assert meta["session_name"] == "Race"
    assert meta["meeting_key"] is None
    assert meta["date_start"] is None
    assert meta["circuit_short_name"] is None
    assert meta["location"] is True
    assert meta["date_end"] == 2.5


async def test_session_metadata_strings_are_cleaned_and_capped_at_100_characters(tmp_path):
    session = {**SESSION, "session_name": "Race\n| x |\x1b" + "y" * 300}
    transport, ledger = recorder(lambda request: httpx.Response(200, json=[session]), tmp_path)

    await get(transport, "https://api.openf1.org/v1/sessions?session_key=latest")

    name = ledger.records[0]["session"]["session_name"]
    assert name.startswith("Race | x | y")
    assert len(name) == 100
    assert json.dumps(name).count("\\n") == 0


# --- reading a saved ledger byte by byte ---------------------------------------------


def test_read_ledger_skips_a_last_line_cut_inside_a_multi_byte_character(tmp_path, capsys):
    path = tmp_path / "ledger.jsonl"
    cut = '{"kind": "sample", "status": "Live — data"}'.encode().split("—".encode())[0]
    path.write_bytes(b'{"kind": "event"}\n' + cut + "—".encode()[:2])

    records = read_ledger(path)

    assert records == [{"kind": "event"}]
    warnings = capsys.readouterr().err.splitlines()
    assert len(warnings) == 1
    assert "ledger.jsonl" in warnings[0]


def test_read_ledger_names_a_line_that_is_not_utf8_when_it_is_not_the_last(tmp_path):
    path = tmp_path / "ledger.jsonl"
    path.write_bytes(b'{"kind": "event"}\n{"status": "\xe2\x80"}\n{"kind": "event"}\n')

    with pytest.raises(ValueError, match=r"ledger\.jsonl:2"):
        read_ledger(path)


def test_a_status_with_unicode_line_separators_goes_through_the_ledger_unchanged(tmp_path):
    ledger = Ledger(tmp_path / "ledger.jsonl")
    first = {"kind": "sample", "status": "a\u2028b\u2029c\u0085d"}
    ledger.add(first)
    ledger.add({"kind": "event", "name": "run_end"})

    assert read_ledger(tmp_path / "ledger.jsonl") == [first, {"kind": "event", "name": "run_end"}]


# --- secrets never reach the ledger text -----------------------------------------------

JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Authorization: Bearer abc123.def-456_ghi", "Authorization: Bearer [REDACTED]"),
        ("authorization: bearer abcdefghijklmnop0123 rejected", "authorization: bearer [REDACTED] rejected"),
        ("BEARER abcdefghijklmnop0123", "BEARER [REDACTED]"),
        ("the header was Bearer abc12", "the header was Bearer [REDACTED]"),
        (f"token {JWT} rejected", "token [REDACTED] rejected"),
        ('{"access_token": "abc123", "ok": 1}', '{"access_token": "[REDACTED]", "ok": 1}'),
        ('{"refresh_token":"abc123"}', '{"refresh_token":"[REDACTED]"}'),
        ('{"password": "hunter 2"}', '{"password": "[REDACTED]"}'),
        ("grant=x&password=hunter2&next=1", "grant=x&password=[REDACTED]&next=1"),
        ("access_token=abc123 failed", "access_token=[REDACTED] failed"),
        ("refresh_token: abc123", "refresh_token: [REDACTED]"),
    ],
)
def test_clean_text_redacts_each_secret_shape(text, expected):
    assert clean_text(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Race",
        "the bearer of the flag",
        "Bearer of the flag",
        "missing bearer authentication for this request",
        '{"detail": "Not authenticated"}',
        "password reset page",
        "eyes on the road",
    ],
)
def test_clean_text_leaves_ordinary_text_unchanged(text):
    assert clean_text(text) == text


def test_clean_text_redacts_before_it_caps_the_length():
    assert clean_text(f"Bearer {JWT}", 14) == "Bearer [REDACT"
    assert "eyJ" not in clean_text(f"x {JWT}", 6)


async def test_a_refused_body_detail_redacts_a_token_cut_short_by_the_excerpt_limit(tmp_path):
    body = b'{"detail": "' + b"x" * 270 + b" " + JWT.encode() + b'"}'
    transport, ledger = recorder(lambda request: httpx.Response(401, content=body), tmp_path)

    await get(transport, "https://api.openf1.org/v1/position")

    detail = ledger.records[0]["detail"]
    assert "eyJ" not in detail
    assert "[REDACTED]" in detail
