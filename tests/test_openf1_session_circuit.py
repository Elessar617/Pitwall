from datetime import UTC, datetime

import pytest

from pitwall.openf1.models import Session, parse_sessions

_BASE = {
    "session_key": 11291,
    "meeting_key": 1285,
    "session_name": "Race",
    "date_start": "2026-05-24T19:00:00+00:00",
    "date_end": "2026-05-24T21:00:00+00:00",
}


def test_session_row_with_five_keys_has_no_circuit_or_location():
    session = parse_sessions([dict(_BASE)])[0]

    assert session.circuit_short_name is None
    assert session.location is None


def test_session_row_keeps_circuit_and_location_values_unchanged():
    row = {**_BASE, "circuit_short_name": "Montreal", "location": "Montréal"}

    session = parse_sessions([row])[0]

    assert session.circuit_short_name == "Montreal"
    assert session.location == "Montréal"


@pytest.mark.parametrize("bad", [None, "", "   ", 7, 1.5, ["x"], {"a": 1}])
def test_session_row_with_blank_or_non_string_circuit_gives_none(bad):
    row = {**_BASE, "circuit_short_name": bad, "location": bad}

    session = parse_sessions([row])[0]

    assert session.circuit_short_name is None
    assert session.location is None


def test_session_constructs_with_the_five_original_keywords():
    session = Session(
        session_key=1,
        meeting_key=2,
        session_name="Race",
        date_start=datetime(2026, 5, 24, 19, 0, tzinfo=UTC),
        date_end=datetime(2026, 5, 24, 21, 0, tzinfo=UTC),
    )

    assert session.circuit_short_name is None
    assert session.location is None
    assert session.circuit_label is None


@pytest.mark.parametrize(
    ("circuit", "location", "expected"),
    [
        ("Silverstone", "Northampton", "Silverstone"),
        ("Silverstone", None, "Silverstone"),
        (None, "Spa", "Spa"),
        (None, None, None),
    ],
)
def test_circuit_label_prefers_circuit_then_location(circuit, location, expected):
    row = {**_BASE, "circuit_short_name": circuit, "location": location}

    assert parse_sessions([row])[0].circuit_label == expected
