import datetime as _dt

from conftest import FIXED_NOW

from pitwall.models import Constructor, Driver, RaceResult, parse_races
from pitwall.screens.results import (
    build_result_rows,
    build_round_rows,
    default_round_index,
)

# ---- Pure helpers tests (AC-2..4) ----


def _c(name):
    return Constructor(constructor_id=name.lower(), url="https://example.invalid", name=name, nationality="X")


def _d(given, family):
    return Driver(
        driver_id=family.lower(),
        permanent_number=1,
        code="DUM",
        url=None,
        given_name=given,
        family_name=family,
        date_of_birth=_dt.date(2000, 1, 1),
        nationality="X",
    )


def _rr(pos, pos_text, pts, grid, laps, status, time_str, driver=None, constructor=None):
    return RaceResult(
        number=44,
        position=pos,
        position_text=pos_text,
        points=pts,
        driver=driver or _d("John", "Doe"),
        constructor=constructor or _c("Ferrari"),
        grid=grid,
        laps=laps,
        status=status,
        time_millis=None,
        time_str=time_str,
        fastest_lap=None,
    )


def test_build_result_rows_formats_per_subcases():
    # Arrange
    res_a = _rr(1, "1", 25.0, 1, 78, "Finished", "+6.271")  # normal
    res_b = _rr(17, "R", 0.0, 4, 64, "Retired", None)  # time_str is None, position_text is R
    res_c = _rr(18, "D", 0.0, 5, 60, "Disqualified", "")  # time_str is ""
    results = [res_a, res_b, res_c]

    # Act
    rows = build_result_rows(results)

    # Assert
    assert len(rows) == 3
    # Pos, Driver, Team, Grid, Laps, Time, Status, Pts
    assert rows[0] == ("1", "John Doe", "Ferrari", "1", "78", "+6.271", "Finished", "25")
    assert rows[1] == ("R", "John Doe", "Ferrari", "4", "64", "—", "Retired", "0")
    assert rows[2] == ("D", "John Doe", "Ferrari", "5", "60", "—", "Disqualified", "0")


def test_build_result_rows_sorts_by_position_with_none_last():
    # Arrange
    r1 = _rr(2, "2", 18.0, 2, 78, "Finished", "+10.0")
    r2 = _rr(None, "R", 0.0, 3, 50, "Accident", None)
    r3 = _rr(1, "1", 25.0, 1, 78, "Finished", "1:30:00")
    r4 = _rr(None, "W", 0.0, 4, 0, "Withdrawn", None)
    results = [r1, r2, r3, r4]

    # Act
    rows = build_result_rows(results)

    # Assert
    assert len(rows) == 4
    assert rows[0][0] == "1"
    assert rows[1][0] == "2"
    assert rows[2][0] in ("R", "W")
    assert rows[3][0] in ("R", "W")
    assert {rows[2][0], rows[3][0]} == {"R", "W"}


def _circuit(circuit_id="monaco"):
    from pitwall.models import Circuit

    return Circuit(
        circuit_id=circuit_id,
        url="https://example.invalid",
        circuit_name="Monaco",
        lat=43.7,
        long=7.4,
        locality="Monte Carlo",
        country="Monaco",
    )


def _race(round_val, race_name, start_dt=None):
    from pitwall.models import Race

    return Race(
        season=2026,
        round=round_val,
        url="https://example.invalid",
        race_name=race_name,
        circuit=_circuit(),
        start=start_dt or _dt.datetime(2026, 6, 7, 13, 0, tzinfo=_dt.UTC),
        fp1=None,
        fp2=None,
        fp3=None,
        qualifying=None,
        sprint=None,
        sprint_qualifying=None,
    )


def test_build_round_rows_sorts_by_round_ascending():
    # Arrange
    race_a = _race(6, "Monaco Grand Prix")
    race_b = _race(1, "Australian Grand Prix")
    race_c = _race(22, "Abu Dhabi Grand Prix")
    races = [race_a, race_b, race_c]

    # Act
    rows = build_round_rows(races)

    # Assert
    assert len(rows) == 3
    assert rows[0] == ("1", "Australian Grand Prix")
    assert rows[1] == ("6", "Monaco Grand Prix")
    assert rows[2] == ("22", "Abu Dhabi Grand Prix")


def test_default_round_index_under_fixed_now(jolpica_payload):
    # Arrange
    races_data = jolpica_payload("races")
    races = parse_races(races_data)

    # Act
    idx = default_round_index(races, FIXED_NOW)

    # Assert
    assert idx == 5


def test_default_round_index_before_season_starts(jolpica_payload):
    # Arrange
    races_data = jolpica_payload("races")
    races = parse_races(races_data)
    first_race_start = races[0].start
    now_before = first_race_start - _dt.timedelta(seconds=1)

    # Act
    idx = default_round_index(races, now_before)

    # Assert
    assert idx is None


def test_default_round_index_at_first_race_start_equality(jolpica_payload):
    # Arrange
    races_data = jolpica_payload("races")
    races = parse_races(races_data)
    first_race_start = races[0].start

    # Act
    idx = default_round_index(races, first_race_start)

    # Assert
    assert idx is None


def test_default_round_index_after_last_race_starts(jolpica_payload):
    # Arrange
    races_data = jolpica_payload("races")
    races = parse_races(races_data)
    last_race_start = races[-1].start
    now_after = last_race_start + _dt.timedelta(seconds=1)

    # Act
    idx = default_round_index(races, now_after)

    # Assert
    assert idx == 21
