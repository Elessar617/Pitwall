"""A bad session row from OpenF1 gives the scheduler a short error."""

import httpx
import pytest
import schedule_live_probe as slp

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
