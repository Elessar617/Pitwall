"""A value of a wrong type in a cache column gives sqlite3.DataError, and the app stays alive."""

import sqlite3
from collections.abc import Callable
from typing import Any, NamedTuple

import pytest
from test_cache_bad_constructor_ids import DRIVER, FIXED_NOW, SEASON, TEAM, damage, run_app_with_damage
from test_cache_bad_dates import seed_with_race

from pitwall.api.jolpica import JolpicaClient
from pitwall.cache.db import get_refresh_log_metadata, set_refresh_log
from pitwall.cache.entities import (
    get_constructor,
    get_driver,
    select_constructor_standings,
    select_constructors,
    select_driver_standings,
    select_drivers,
    select_race_results,
    select_races,
    upsert_constructor_standings,
    upsert_constructors,
    upsert_drivers,
    upsert_race_results,
)
from pitwall.cache.store import SeasonStore
from pitwall.models import ConstructorStanding, FastestLap, RaceResult

ERROR_TEXT = "a column of the cache has a value of the wrong type"
ROUND = 1
CONSTRUCTOR_STANDING = ConstructorStanding(position=1, position_text="1", points=25.0, wins=1, constructor=TEAM)
RESULT = RaceResult(
    number=1,
    position=1,
    position_text="1",
    points=25.0,
    driver=DRIVER,
    constructor=TEAM,
    grid=1,
    laps=58,
    status="Finished",
    time_millis=5400000,
    time_str="1:30:00.000",
    fastest_lap=FastestLap(rank=1, lap=40, time="1:20.000"),
)
# A wrong value for each letter: SQLite keeps a text in an INTEGER or REAL column, and a blob in a TEXT column.
WRONG_VALUES = {"i": "x", "I": "x", "r": "x", "t": b"x", "T": b"x"}


class Column(NamedTuple):
    table: str
    name: str
    letter: str


def columns(table: str, names: str, letters: str) -> list[Column]:
    return [Column(table, name, letter) for name, letter in zip(names.split(), letters, strict=True)]


DRIVER_COLUMNS = columns(
    "drivers", "driver_id permanent_number code url given_name family_name date_of_birth nationality", "tITTttTT"
)
CONSTRUCTOR_COLUMNS = columns("constructors", "constructor_id url name nationality", "tttt")
RACE_COLUMNS = columns(
    "races",
    "round url race_name circuit_id circuit_url circuit_name lat long locality country start fp1 fp2 fp3 qualifying sprint sprint_qualifying",
    "itttttrrtttTTTTTT",
)
SESSION_START_COLUMNS = columns("races", "start fp1 fp2 fp3 qualifying sprint sprint_qualifying", "tTTTTTT")
# A key column that a SELECT joins or filters on is left out: a wrong key drops the row, so no check can see it.
JOINED = DRIVER_COLUMNS[1:]
JOINED_CONSTRUCTOR = CONSTRUCTOR_COLUMNS[1:]
READERS: dict[str, tuple[Callable[[sqlite3.Connection], Any], list[Column]]] = {
    "races": (lambda c: select_races(c, SEASON), RACE_COLUMNS),
    "drivers": (lambda c: select_drivers(c), DRIVER_COLUMNS),
    "drivers_by_season": (lambda c: select_drivers(c, SEASON), JOINED),
    "driver": (lambda c: get_driver(c, DRIVER.driver_id), JOINED),
    "constructors": (lambda c: select_constructors(c), CONSTRUCTOR_COLUMNS),
    "constructors_by_season": (lambda c: select_constructors(c, SEASON), JOINED_CONSTRUCTOR),
    "constructor": (lambda c: get_constructor(c, TEAM.constructor_id), JOINED_CONSTRUCTOR),
    "driver_standings": (
        lambda c: select_driver_standings(c, SEASON),
        columns("driver_standings", "position position_text points wins constructor_ids", "itrit") + JOINED,
    ),
    "constructor_standings": (
        lambda c: select_constructor_standings(c, SEASON),
        columns("constructor_standings", "position position_text points wins", "itri") + JOINED_CONSTRUCTOR,
    ),
    "race_results": (
        lambda c: select_race_results(c, SEASON, ROUND),
        columns(
            "race_results",
            "number position position_text points grid laps status time_millis time_str fastest_lap_rank fastest_lap_lap fastest_lap_time",
            "iItriitITIIT",
        )
        + JOINED
        + JOINED_CONSTRUCTOR,
    ),
    "refresh_log": (
        lambda c: get_refresh_log_metadata(c, f"schedule:{SEASON}"),
        columns("refresh_log", "fetched_at record_count", "tI"),
    ),
}
CASES = [(reader, column) for reader, (_, cols) in READERS.items() for column in cols]
CASE_IDS = [f"{reader}:{column.table}.{column.name}" for reader, column in CASES]
REAL_CASES = [case for case in CASES if case[1].letter == "r"]
REAL_IDS = [f"{reader}:{column.table}.{column.name}" for reader, column in REAL_CASES]


def seed_everything(conn: sqlite3.Connection) -> None:
    seed_with_race(conn)
    upsert_drivers(conn, [DRIVER], SEASON)
    upsert_constructors(conn, [TEAM], SEASON)
    upsert_constructor_standings(conn, SEASON, [CONSTRUCTOR_STANDING])
    upsert_race_results(conn, SEASON, ROUND, [RESULT])
    set_refresh_log(conn, f"schedule:{SEASON}", FIXED_NOW, record_count=1)


def put(conn: sqlite3.Connection, column: Column, value: Any) -> None:
    # A damaged file has no foreign key check, and a key column changes in some cases.
    conn.execute("PRAGMA foreign_keys = OFF")
    damage(conn, f"UPDATE {column.table} SET {column.name} = ?", (value,))  # noqa: S608 - names come from the fixed column table of this file


@pytest.mark.parametrize(("reader", "column"), CASES, ids=CASE_IDS)
def test_a_wrong_type_in_a_column_is_a_data_error(db_conn, reader, column):
    seed_everything(db_conn)
    put(db_conn, column, WRONG_VALUES[column.letter])

    with pytest.raises(sqlite3.DataError) as raised:
        READERS[reader][0](db_conn)

    assert str(raised.value) == ERROR_TEXT


@pytest.mark.parametrize("column", SESSION_START_COLUMNS, ids=[c.name for c in SESSION_START_COLUMNS])
async def test_a_wrong_type_in_a_session_start_column_is_a_data_error(db_conn, make_failing_transport, column):
    seed_everything(db_conn)
    put(db_conn, column, WRONG_VALUES[column.letter])
    client = JolpicaClient(transport=make_failing_transport([]))
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)

    with pytest.raises(sqlite3.DataError, match=ERROR_TEXT):
        await store.get_driver_standings(SEASON)

    await client.aclose()


@pytest.mark.parametrize(("reader", "column"), REAL_CASES, ids=REAL_IDS)
def test_an_infinite_number_is_a_data_error(db_conn, reader, column):
    seed_everything(db_conn)
    damage(db_conn, f"UPDATE {column.table} SET {column.name} = 9e999")  # noqa: S608 - names come from the fixed column table of this file

    with pytest.raises(sqlite3.DataError) as raised:
        READERS[reader][0](db_conn)

    assert str(raised.value) == ERROR_TEXT


def test_the_wrong_type_text_holds_no_value(db_conn):
    seed_everything(db_conn)
    put(db_conn, Column("drivers", "family_name", "t"), b"SECRET-VALUE")

    with pytest.raises(sqlite3.DataError) as raised:
        select_drivers(db_conn)

    assert str(raised.value) == ERROR_TEXT
    assert "SECRET" not in str(raised.value)
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None


def test_good_rows_read_as_before(db_conn):
    seed_everything(db_conn)
    before = {reader: read(db_conn) for reader, (read, _) in READERS.items()}
    for _, cols in READERS.values():
        for column in cols:
            if column.letter.isupper():
                put(db_conn, column, None)
    damage(db_conn, "UPDATE driver_standings SET points = 25")

    after = {reader: read(db_conn) for reader, (read, _) in READERS.items()}

    assert after["races"][0].fp1 is None
    assert after["drivers"][0].permanent_number is None
    assert after["refresh_log"][1] is None
    points = after["driver_standings"][0].points
    assert points == 25.0
    assert isinstance(points, float)
    assert before["driver_standings"][0].points == 25.0


APP_CASES = [
    ("races", "round", "x"),
    ("drivers", "family_name", b"x"),
    ("constructors", "name", b"x"),
    ("driver_standings", "position", "x"),
    ("driver_standings", "points", float("inf")),
]


@pytest.mark.parametrize(("table", "name", "value"), APP_CASES, ids=[f"{t}.{n}" for t, n, _ in APP_CASES])
async def test_the_app_stays_alive_and_shows_load_failed_for_a_wrong_type(
    db_conn, make_failing_transport, table, name, value
):
    seed_everything(db_conn)
    put(db_conn, Column(table, name, "t"), value)

    running, sub_title, load_error = await run_app_with_damage(db_conn, make_failing_transport)

    assert running
    assert sub_title == "season 2026 · load failed"
    assert load_error == ERROR_TEXT
