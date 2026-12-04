"""A bad constructor_ids column of the cache gives sqlite3.DataError, and the app stays alive."""

import datetime
import sqlite3

import pytest

from pitwall.api.jolpica import JolpicaClient
from pitwall.app import PitwallApp
from pitwall.cache.db import select_driver_standings, set_refresh_log, upsert_driver_standings
from pitwall.cache.store import SeasonStore
from pitwall.config import AppConfig
from pitwall.models import Constructor, Driver, DriverStanding

SEASON = 2026
FIXED_NOW = datetime.datetime(2026, 6, 9, 14, 30, tzinfo=datetime.UTC)
ERROR_TEXT = "driver_standings.constructor_ids is not a JSON list of text"
TEAM = Constructor(constructor_id="red_bull", url="https://example.test/rb", name="Red Bull", nationality="Austrian")
DRIVER = Driver("max", 1, "VER", "https://example.test/max", "Max", "Verstappen", datetime.date(1997, 9, 30), "Dutch")
STANDING = DriverStanding(position=1, position_text="1", points=25.0, wins=1, driver=DRIVER, constructors=[TEAM])
# A valid list nested far past the depth that the JSON decoder accepts.
DEEP_LIST = "[" * 20000 + "]" * 20000
# The column text is the six ASCII characters of the JSON escape. It decodes to a lone surrogate that UTF-8 cannot encode.
LONE_SURROGATE = '["\\ud800"]'
BAD_COLUMNS = ["not json", "", "5", "null", "{}", '"red_bull"', "[1]", "[[1]]", DEEP_LIST, LONE_SURROGATE]
SPECIAL_IDS = {DEEP_LIST: "deep", LONE_SURROGATE: "lone_surrogate"}


def seed_fresh_season(conn: sqlite3.Connection) -> None:
    """Write one good standing and fresh refresh log rows, so a read serves the cache and asks no network."""
    upsert_driver_standings(conn, SEASON, [STANDING])
    set_refresh_log(conn, f"schedule:{SEASON}", FIXED_NOW, record_count=0)
    set_refresh_log(conn, f"driver_standings:{SEASON}", FIXED_NOW, record_count=1)
    set_refresh_log(conn, f"constructor_standings:{SEASON}", FIXED_NOW, record_count=0)


def damage(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> None:
    """Run one UPDATE that puts a bad value into the cache, as a damaged file would."""
    conn.execute(sql, params)
    conn.commit()


def set_constructor_ids(conn: sqlite3.Connection, raw: str) -> None:
    damage(conn, "UPDATE driver_standings SET constructor_ids = ?", (raw,))


@pytest.mark.parametrize("raw", BAD_COLUMNS, ids=[SPECIAL_IDS.get(raw, repr(raw)) for raw in BAD_COLUMNS])
def test_select_driver_standings_raises_data_error_for_a_bad_column(db_conn, raw):
    upsert_driver_standings(db_conn, SEASON, [STANDING])
    set_constructor_ids(db_conn, raw)

    with pytest.raises(sqlite3.DataError) as raised:
        select_driver_standings(db_conn, SEASON)

    assert str(raised.value) == ERROR_TEXT
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None


@pytest.mark.parametrize(("raw", "ids"), [('["red_bull"]', ["red_bull"]), ("[]", [])])
def test_select_driver_standings_still_reads_a_good_column(db_conn, raw, ids):
    upsert_driver_standings(db_conn, SEASON, [STANDING])
    set_constructor_ids(db_conn, raw)

    standings = select_driver_standings(db_conn, SEASON)

    assert [[c.constructor_id for c in s.constructors] for s in standings] == [ids]


async def test_the_store_gives_the_data_error_for_a_bad_column(db_conn, make_failing_transport):
    seed_fresh_season(db_conn)
    set_constructor_ids(db_conn, "not json")
    client = JolpicaClient(transport=make_failing_transport([]))
    store = SeasonStore(db_conn, client, now=lambda: FIXED_NOW)

    with pytest.raises(sqlite3.DataError, match=ERROR_TEXT):
        await store.get_driver_standings(SEASON)

    await client.aclose()


async def run_app_with_damage(conn, transport_factory) -> tuple[bool, str, str | None]:
    """Start the app on a damaged cache. Give back whether it lives, its subtitle and its load error."""
    client = JolpicaClient(transport=transport_factory([]))
    app = PitwallApp(config=AppConfig(season=SEASON), store=SeasonStore(conn, client, now=lambda: FIXED_NOW))
    async with app.run_test() as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        state = (app.is_running, app.sub_title, app.load_error)
    await client.aclose()
    return state


async def test_the_app_stays_alive_and_shows_load_failed_for_a_bad_column(db_conn, make_failing_transport):
    seed_fresh_season(db_conn)
    set_constructor_ids(db_conn, "not json")

    running, sub_title, load_error = await run_app_with_damage(db_conn, make_failing_transport)

    assert running
    assert sub_title == "season 2026 · load failed"
    assert load_error == ERROR_TEXT
