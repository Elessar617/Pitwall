"""A network value in a parse error text is cut to 200 characters. A value too deep for a text has a fixed text."""

import json
from collections.abc import Callable
from typing import Any

import pytest
from deep_json import too_deep_list

from pitwall import errors
from pitwall.errors import DataParseError
from pitwall.models import (
    coerce_float,
    coerce_int,
    coerce_position,
    coerce_required_string,
    parse_drivers,
    parse_races,
)
from pitwall.openf1.errors import OpenF1DataError
from pitwall.openf1.models import parse_drivers as parse_openf1_drivers

DEEP_LEVELS = 9000
# Measured: the longest value that a coerce path echoes from a real answer has 173 characters.
LONGEST_REAL_VALUE = 173
MAX_TEXT = 300
# The text that stands for a value that str and repr refuse with RecursionError.
TOO_DEEP_TEXT = "<nested too deep>"


def deep_list() -> Any:
    return json.loads("[" * DEEP_LEVELS + "]" * DEEP_LEVELS)


# Each builder gets the value, and gives the text and the fixed words around the value.
BUILDERS: dict[str, tuple[Callable[[Any], DataParseError], str, str]] = {
    "coercion": (
        lambda v: DataParseError.malformed_coercion("integer", "n", v),
        "Malformed integer value for field 'n': ",
        "",
    ),
    "datetime": (
        lambda v: DataParseError.malformed_coercion("datetime", "d", v),
        "Malformed datetime for field 'd': ",
        "",
    ),
    "falsey_session": (
        lambda v: DataParseError.present_but_falsey_session("q", v),
        "Present-but-falsey session block for 'q': ",
        "",
    ),
    "required_string": (
        lambda v: DataParseError.invalid_required_string("f", v),
        "Field 'f' must be a non-empty string, got ",
        "",
    ),
    "dob": (lambda v: DataParseError.malformed_dob(v), "Malformed dateOfBirth: '", "'"),
    "pagination": (
        lambda v: DataParseError.pagination_overflow(v, 5),
        "Pagination overflow: MRData total (",
        ") exceeds returned records (5)",
    ),
}


def shown(builder: str, value: str) -> str:
    """The value as the builder writes it before any cut."""
    return repr(value) if builder == "required_string" else value


def test_value_limit_is_200_characters() -> None:
    assert errors.MAX_VALUE_CHARS == 200
    assert errors.MAX_VALUE_CHARS >= LONGEST_REAL_VALUE


@pytest.mark.parametrize("builder", sorted(BUILDERS))
def test_a_value_of_200_characters_stays_byte_for_byte(builder: str) -> None:
    make, head, tail = BUILDERS[builder]
    value = "v" * 200 if builder != "required_string" else "v" * 198  # repr adds two quotes
    text = str(make(value))

    assert text == head + shown(builder, value) + tail
    assert len(shown(builder, value)) == 200


@pytest.mark.parametrize("builder", sorted(BUILDERS))
def test_a_value_of_201_characters_is_cut_to_197_and_three_dots(builder: str) -> None:
    make, head, tail = BUILDERS[builder]
    value = "v" * 201 if builder != "required_string" else "v" * 199
    text = str(make(value))

    assert text == head + shown(builder, value)[:197] + "..." + tail


@pytest.mark.parametrize(
    ("value", "start"),
    [
        pytest.param("v" * 200 + "\x1b", "'" + "v" * 196, id="the_201st_character_counts"),
        pytest.param("v" * 201 + "\x1b", "v" * 197, id="the_202nd_character_does_not_count"),
    ],
)
def test_only_the_first_201_characters_decide_if_a_value_is_escaped(value: str, start: str) -> None:
    make, head, tail = BUILDERS["coercion"]

    assert str(make(value)) == head + start + "..." + tail


@pytest.mark.parametrize("builder", ["coercion", "datetime", "falsey_session", "required_string"])
def test_a_value_nested_9000_levels_gives_a_text_of_at_most_300_characters(builder: str) -> None:
    make = BUILDERS[builder][0]

    assert len(str(make(deep_list()))) <= MAX_TEXT


@pytest.mark.parametrize("builder", sorted(BUILDERS))
def test_a_value_that_is_too_deep_for_a_text_shows_as_a_fixed_text(builder: str) -> None:
    make, head, tail = BUILDERS[builder]

    assert str(make(too_deep_list())) == head + TOO_DEEP_TEXT + tail


def test_a_date_of_birth_of_100000_characters_gives_a_text_of_at_most_300_characters() -> None:
    assert len(str(DataParseError.malformed_dob("9" * 100000))) <= MAX_TEXT


def parse_driver_name(value: Any) -> None:
    row = {"driver_number": 1, "name_acronym": value, "full_name": "n", "team_name": "t"}
    parse_openf1_drivers([row])


CALLERS: dict[str, Callable[[Any], object]] = {
    "coerce_int": lambda v: coerce_int(v, "n"),
    "coerce_float": lambda v: coerce_float(v, "n"),
    "coerce_position": coerce_position,
    "coerce_required_string": lambda v: coerce_required_string(v, "n"),
    "openf1_driver": parse_driver_name,
}


@pytest.mark.parametrize("make_value", [deep_list, too_deep_list])
@pytest.mark.parametrize("caller", sorted(CALLERS))
def test_each_caller_gives_a_short_text_for_a_deep_value(caller: str, make_value: Callable[[], Any]) -> None:
    with pytest.raises((DataParseError, OpenF1DataError)) as raised:
        CALLERS[caller](make_value())

    assert len(str(raised.value)) <= MAX_TEXT


# The parser joins the date and the time to one text before it reads them, so each of the two has its own case.
RACE_FIELDS = {
    "round": f"Malformed integer value for field 'round': {TOO_DEEP_TEXT}",
    "date": f"Malformed datetime for field 'start': {TOO_DEEP_TEXT}T04:00:00Z",
    "time": f"Malformed datetime for field 'start': 2026-03-08T{TOO_DEEP_TEXT}",
}


@pytest.mark.parametrize("field", sorted(RACE_FIELDS))
def test_a_race_field_that_is_too_deep_for_a_text_is_a_data_parse_error(jolpica_payload, field: str) -> None:
    payload = jolpica_payload("races")
    payload["MRData"]["RaceTable"]["Races"][0][field] = too_deep_list()

    with pytest.raises(DataParseError) as raised:
        parse_races(payload)

    assert str(raised.value) == RACE_FIELDS[field]


def test_a_long_date_of_birth_gives_a_short_text() -> None:
    driver = {"driverId": "x", "givenName": "A", "familyName": "B", "dateOfBirth": "9" * 100000}
    payload = {"MRData": {"DriverTable": {"Drivers": [driver]}}}

    with pytest.raises(DataParseError) as raised:
        parse_drivers(payload)

    assert len(str(raised.value)) <= MAX_TEXT


def test_a_pagination_total_of_300_digits_is_cut_in_the_text() -> None:
    text = str(DataParseError.pagination_overflow(10**300, 5))

    assert text == "Pagination overflow: MRData total (" + ("1" + "0" * 300)[:197] + "...) exceeds returned records (5)"


NOT_TEXT_DOBS: dict[str, Any] = {
    "int": 19900101,
    "float": 1.5,
    "bool": True,
    "short_list": [1, 2],
    "long_list": list(range(300)),
    "deep_list": deep_list(),
    "dict": {"a": 1},
}


@pytest.mark.parametrize("dob", list(NOT_TEXT_DOBS), ids=list(NOT_TEXT_DOBS))
def test_a_date_of_birth_that_is_not_text_is_a_short_data_parse_error(dob: str) -> None:
    driver = {"driverId": "x", "givenName": "A", "familyName": "B", "dateOfBirth": NOT_TEXT_DOBS[dob]}
    payload = {"MRData": {"DriverTable": {"Drivers": [driver]}}}

    with pytest.raises(DataParseError) as raised:
        parse_drivers(payload)

    assert str(raised.value).startswith("Malformed dateOfBirth: '")
    assert len(str(raised.value)) <= MAX_TEXT


# A value with a control character, a line break or a lone surrogate cannot be written to a terminal as it is.
UNPRINTABLE_VALUES = {
    "escape": "a\x1b[31mb",
    "bell": "a\x07b",
    "c1": "a\x9b31mb",
    "line_break": "a\nb",
    "carriage_return": "a\rb",
    "no_break_space": "a\xa0b",
    "lone_surrogate": "a\ud800b",
}
# passes-by-design: the builder "required_string" writes repr(value) before the clip, so its texts are printable today.


@pytest.mark.parametrize("builder", sorted(BUILDERS))
@pytest.mark.parametrize("kind", sorted(UNPRINTABLE_VALUES))
def test_a_value_that_is_not_printable_shows_in_its_escaped_form(builder: str, kind: str) -> None:
    make, head, tail = BUILDERS[builder]
    value = UNPRINTABLE_VALUES[kind]
    text = str(make(value))

    assert text == head + repr(value) + tail
    assert text.isprintable()
    assert len(text) <= MAX_TEXT


@pytest.mark.parametrize("builder", sorted(BUILDERS))
def test_an_escape_after_199_characters_gives_a_printable_text_of_at_most_300_characters(builder: str) -> None:
    value = "v" * 199 + "\x1b"
    text = str(BUILDERS[builder][0](value))

    assert text.isprintable()
    assert len(text) <= MAX_TEXT
    assert "\x1b" not in text


@pytest.mark.parametrize("builder", sorted(BUILDERS))
def test_an_accent_and_an_emoji_stay_as_they_are(builder: str) -> None:
    make, head, tail = BUILDERS[builder]
    value = "Pérez 🏎"
    text = str(make(value))

    assert text == head + shown(builder, value) + tail
