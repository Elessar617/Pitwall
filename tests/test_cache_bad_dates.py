"""A bad date in a cache column gives sqlite3.DataError, and the app stays alive."""

import datetime
import sqlite3
from typing import Any

import pytest
from test_cache_bad_constructor_ids import (
    FIXED_NOW,
    SEASON,
    damage,
    run_app_with_damage,
    seed_fresh_season,
)

from pitwall.api.jolpica import JolpicaClient
from pitwall.cache.db import from_db_date, from_db_datetime, get_refresh_log_metadata, select_races
from pitwall.cache.entities import select_driver_standings, upsert_races
from pitwall.cache.store import SeasonStore
from pitwall.models import Circuit, Race

ERROR_TEXT = "a date column of the cache is not an ISO 8601 date"
UTC = datetime.UTC
CIRCUIT = Circuit("albert_park", "https://example.test/c", "Albert Park", -37.8, 144.9, "Melbourne", "Australia")
RACE = Race(
    SEASON, 1, "https://example.test/r", "Australian GP", CIRCUIT, FIXED_NOW, FIXED_NOW, None, None, None, None, None
)

# Each value is a column value that no ISO 8601 date reader accepts as a datetime.
BAD_DATETIMES: dict[str, Any] = {
    "not_a_date": "not a date",
    "empty": "",
    "month_13": "2026-13-01",
    "feb_30": "2026-02-30",
    "offset_99": "2026-01-01T00:00:00+99:00",
    "year_1_offset": "0001-01-01T00:00:00+05:00",
    "year_9999_offset": "9999-12-31T23:00:00-05:00",
    "bytes": b"2026-01-01",
    "int": 5,
    "float": 5.0,
    "long_text": "9" * 100000,
}
# A date column has no time part, so a datetime text is bad here too.
BAD_DATES: dict[str, Any] = {**BAD_DATETIMES, "datetime_text": "2026-01-01T00:00:00"}
GOOD_DATETIMES = {
    "20260101": datetime.datetime(2026, 1, 1, tzinfo=UTC),
    "2026-01-01": datetime.datetime(2026, 1, 1, tzinfo=UTC),
    "2026-W01-1": datetime.datetime(2025, 12, 29, tzinfo=UTC),
    "2026-01-01T00:00:00": datetime.datetime(2026, 1, 1, tzinfo=UTC),
    "2026-01-01T00:00:00Z": datetime.datetime(2026, 1, 1, tzinfo=UTC),
    "2026-01-01T00:00:00+00:00": datetime.datetime(2026, 1, 1, tzinfo=UTC),
}
GOOD_DATES = {
    "20260101": datetime.date(2026, 1, 1),
    "2026-01-01": datetime.date(2026, 1, 1),
    "2026-W01-1": datetime.date(2025, 12, 29),
}


def assert_clean_data_error(raised: pytest.ExceptionInfo[BaseException]) -> None:
    assert isinstance(raised.value, sqlite3.DataError)
    assert str(raised.value) == ERROR_TEXT
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None


@pytest.mark.parametrize("value", BAD_DATETIMES.values(), ids=BAD_DATETIMES.keys())
def test_a_bad_datetime_column_is_a_data_error(value: Any) -> None:
    with pytest.raises(sqlite3.DataError) as raised:
        from_db_datetime(value)

    assert_clean_data_error(raised)


@pytest.mark.parametrize("value", BAD_DATES.values(), ids=BAD_DATES.keys())
def test_a_bad_date_column_is_a_data_error(value: Any) -> None:
    with pytest.raises(sqlite3.DataError) as raised:
        from_db_date(value)

    assert_clean_data_error(raised)


def test_good_date_columns_read_as_before() -> None:
    assert from_db_datetime(None) is None
    assert from_db_date(None) is None
    assert {raw: from_db_datetime(raw) for raw in GOOD_DATETIMES} == GOOD_DATETIMES
    assert {raw: from_db_date(raw) for raw in GOOD_DATES} == GOOD_DATES


def seed_with_race(conn: sqlite3.Connection) -> None:
    upsert_races(conn, [RACE], SEASON)
    seed_fresh_season(conn)


COLUMNS = {
    "races.start": "UPDATE races SET start = 'not a date'",
    "races.fp1": "UPDATE races SET fp1 = '2026-13-01'",
    "drivers.date_of_birth": "UPDATE drivers SET date_of_birth = 'not a date'",
    "refresh_log.fetched_at": "UPDATE refresh_log SET fetched_at = 'not a date' WHERE scope = 'schedule:2026'",
}


@pytest.mark.parametrize("column", COLUMNS)
async def test_the_store_gives_the_data_error_for_a_bad_date(db_conn, make_failing_transport, column):
    seed_with_race(db_conn)
    damage(db_conn, COLUMNS[column])
    client = JolpicaClient(transport=make_failing_transport([]))
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)

    with pytest.raises(sqlite3.DataError) as raised:
        await store.get_schedule(SEASON)
        await store.get_driver_standings(SEASON)

    assert_clean_data_error(raised)
    await client.aclose()


def test_the_readers_of_the_store_raise_the_same_error(db_conn):
    seed_with_race(db_conn)
    damage(db_conn, COLUMNS["races.start"])
    damage(db_conn, COLUMNS["drivers.date_of_birth"])
    damage(db_conn, COLUMNS["refresh_log.fetched_at"])

    for read in (
        lambda: select_races(db_conn, SEASON),
        lambda: select_driver_standings(db_conn, SEASON),
        lambda: get_refresh_log_metadata(db_conn, f"schedule:{SEASON}"),
    ):
        with pytest.raises(sqlite3.DataError) as raised:
            read()
        assert_clean_data_error(raised)


@pytest.mark.parametrize("column", COLUMNS)
async def test_the_app_stays_alive_and_shows_load_failed_for_a_bad_date(db_conn, make_failing_transport, column):
    seed_with_race(db_conn)
    damage(db_conn, COLUMNS[column])

    running, sub_title, load_error = await run_app_with_damage(db_conn, make_failing_transport)

    assert running
    assert sub_title == "season 2026 · load failed"
    assert load_error == ERROR_TEXT
