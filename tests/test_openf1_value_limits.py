"""A date or a number that no session can have is a data error."""

from typing import Any

import pytest

from pitwall import config
from pitwall.errors import DataParseError
from pitwall.models import coerce_float
from pitwall.openf1 import models
from pitwall.openf1.errors import OpenF1DataError
from pitwall.screens.track_map import build_outline, build_projection, render_map

OUT_OF_RANGE_DATES = [
    "9999-12-31T23:00:00-05:00",
    "9999-12-31T22:00:00+00:00",
    "0001-01-01T00:00:00+00:00",
    "0001-01-01T00:30:00+05:00",
    "1949-12-31T23:59:59+00:00",
    "2101-01-01T00:00:00+00:00",
]
EDGE_DATES = ["1950-01-01T00:00:00+14:00", "2100-12-31T23:59:59-12:00"]
GOOD_DATE = "2026-05-24T19:00:00+00:00"
# The largest real lap has 133.826 s and the largest real coordinate has 16761 (measured on the local capture).
LARGEST_REAL_LAP_S = 133.826
LARGEST_REAL_COORDINATE = 16761
HUGE = 10**400


def session_row(start: str, end: str = GOOD_DATE) -> dict[str, Any]:
    return {"session_key": 1, "meeting_key": 2, "session_name": "Race", "date_start": start, "date_end": end}


DATE_PARSERS = {
    "sessions": (models.parse_sessions, lambda value: session_row(value), "date_start"),
    "position": (models.parse_position, lambda value: {"date": value, "driver_number": 1, "position": 1}, "date"),
    "laps": (models.parse_laps, lambda value: {"driver_number": 1, "lap_number": 1, "date_start": value}, "date_start"),
}


@pytest.mark.parametrize("value", OUT_OF_RANGE_DATES)
@pytest.mark.parametrize("parser", DATE_PARSERS)
def test_a_date_outside_the_limits_is_a_data_error(parser, value):
    parse, build, field = DATE_PARSERS[parser]

    with pytest.raises(OpenF1DataError) as raised:
        parse([build(value)])

    assert str(raised.value) == f"Malformed datetime for field '{field}': {value}"


@pytest.mark.parametrize("value", EDGE_DATES)
@pytest.mark.parametrize("parser", DATE_PARSERS)
def test_a_date_at_the_limits_is_read(parser, value):
    parse, build, _ = DATE_PARSERS[parser]

    rows = parse([build(value)])

    assert len(rows) == 1


def test_the_date_limits_are_the_season_limits():
    assert models.MIN_DATE_YEAR == config.MIN_SEASON
    assert models.MAX_DATE_YEAR == config.MAX_SEASON


def lap_row(duration: Any) -> dict[str, Any]:
    return {"driver_number": 1, "lap_number": 1, "lap_duration": duration}


@pytest.mark.parametrize("duration", [10**30, -(10**30), HUGE, 1e308, 86400.1, -86400.1])
def test_a_lap_duration_over_one_day_is_a_data_error(duration):
    with pytest.raises(OpenF1DataError) as raised:
        models.parse_laps([lap_row(duration)])

    assert str(raised.value).startswith("Malformed float value for field 'lap_duration': ")


def test_a_lap_duration_of_one_day_is_read():
    assert models.parse_laps([lap_row(86400)])[0].lap_duration == 86400.0


def too_large(parse, row, field, value):
    return parse([{**row, field: value}])


NUMBER_CASES = {
    "gap_to_leader": (models.parse_intervals, {"date": GOOD_DATE, "driver_number": 1, "interval": 0.5}, "gap_value"),
    "interval": (models.parse_intervals, {"date": GOOD_DATE, "driver_number": 1, "gap_to_leader": 0.5}, "gap_value"),
    "pit_duration": (models.parse_pit, {"date": GOOD_DATE, "driver_number": 1}, "float"),
    "x": (models.parse_location, {"date": GOOD_DATE, "driver_number": 1, "y": 0.0}, "float"),
    "y": (models.parse_location, {"date": GOOD_DATE, "driver_number": 1, "x": 0.0}, "float"),
}


@pytest.mark.parametrize("field", NUMBER_CASES)
def test_a_number_too_large_for_a_float_is_a_data_error(field):
    parse, row, kind = NUMBER_CASES[field]

    with pytest.raises(OpenF1DataError) as raised:
        too_large(parse, row, field, HUGE)

    assert str(raised.value).startswith(f"Malformed {kind} value for field '{field}': ")


def test_a_whole_number_too_large_for_a_float_is_a_data_error_in_the_shared_coercion():
    with pytest.raises(DataParseError, match="Malformed float value for field 'f'"):
        coerce_float(HUGE, "f")


@pytest.mark.parametrize("value", [1000001, -1000001, 1e308, -1e308])
@pytest.mark.parametrize("field", ["x", "y"])
def test_a_coordinate_over_the_limit_is_a_data_error(field, value):
    parse, row, _ = NUMBER_CASES[field]

    with pytest.raises(OpenF1DataError) as raised:
        too_large(parse, row, field, value)

    assert str(raised.value).startswith(f"Malformed float value for field '{field}': ")


def test_the_limits_are_over_the_largest_real_values():
    assert models.MAX_LAP_DURATION_S > LARGEST_REAL_LAP_S
    assert models.MAX_COORDINATE > LARGEST_REAL_COORDINATE


def test_the_map_of_coordinates_at_the_limit_has_no_error():
    limit = 1_000_000.0
    rows = [
        {"date": GOOD_DATE, "driver_number": n, "x": x, "y": y}
        for n, (x, y) in enumerate([(limit, limit), (-limit, -limit)])
    ]
    points = models.parse_location(rows)

    projection = build_projection(points)
    outline = build_outline(points, projection)

    assert render_map(outline, {p.driver_number: p for p in points}, projection, {}).plain
