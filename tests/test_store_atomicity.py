"""Behavior tests for SeasonStore: a refresh that fails to parse leaves the cached profiles and logs untouched."""

import copy
import datetime

import httpx
import pytest
from conftest import wrap_transport

from pitwall.api.jolpica import JolpicaClient
from pitwall.cache.db import (
    get_constructor,
    get_driver,
    get_refresh_log,
    select_driver_standings,
    select_race_results,
    set_refresh_log,
    upsert_constructors,
    upsert_driver_standings,
    upsert_drivers,
    upsert_race_results,
    upsert_races,
)
from pitwall.cache.store import SeasonStore, Source
from pitwall.models import (
    Circuit,
    Constructor,
    Driver,
    DriverStanding,
    Race,
    RaceResult,
    parse_driver_standings,
)


def _seed_old_profiles_and_standing(db_conn):
    """Seed shared profiles named OldName and OldTeam, one driver standing and its stale log."""
    # Setup: Seed baseline profiles and standings.
    old_driver = Driver(
        driver_id="shared",
        permanent_number=10,
        code="SHD",
        url="http://shared.com",
        given_name="OldName",
        family_name="OldFamily",
        date_of_birth=datetime.date(1990, 1, 1),
        nationality="British",
    )
    old_constructor = Constructor(
        constructor_id="shared_team",
        url="http://shared-c.com",
        name="OldTeam",
        nationality="British",
    )
    upsert_drivers(db_conn, [old_driver])
    upsert_constructors(db_conn, [old_constructor])

    ds_old = DriverStanding(
        position=1,
        position_text="1",
        points=10.0,
        wins=1,
        driver=old_driver,
        constructors=[old_constructor],
    )
    upsert_driver_standings(db_conn, season=2026, standings=[ds_old])

    stale_time = datetime.datetime(2026, 6, 8, 10, 0, tzinfo=datetime.UTC)
    set_refresh_log(db_conn, "driver_standings:2026", stale_time, record_count=1)
    return old_driver, old_constructor, ds_old, stale_time


async def _check_a_null_standing_serves_stale(db_conn, jolpica_payload, mock_now, stale_time, ds_old):
    """Refresh with a null positionText and check that the store serves the stale cache."""
    # Configure mock transport to return standings payload with new profile info,
    # but a bad standing entry with positionText=null (None) to trigger DB constraint failure.
    standings_payload = copy.deepcopy(jolpica_payload("driverstandings"))
    standing_list = standings_payload["MRData"]["StandingsTable"]["StandingsLists"][0]["DriverStandings"]
    # Clear other entries to keep it simple, leaving only 2 entries
    standing_list[0]["Driver"]["driverId"] = "shared"
    standing_list[0]["Driver"]["givenName"] = "NewNameFromFailedRefresh"
    standing_list[0]["Driver"]["familyName"] = "NewFamily"
    standing_list[0]["Constructors"][0]["constructorId"] = "shared_team"
    standing_list[0]["Constructors"][0]["name"] = "NewTeam"
    # Make it fail by setting positionText to null (None)
    standing_list[0]["positionText"] = None

    def standings_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=standings_payload)

    client1 = JolpicaClient(transport=wrap_transport(standings_handler))
    store1 = SeasonStore(db_conn, client1, now=lambda: mock_now)

    # The fetch happens (mock_now is 24h+ past stale_time) but the parse
    # boundary rejects the null positionText -> the store serves stale cache.
    result1 = await store1.get_driver_standings(season=2026)
    assert result1.source is Source.STALE_CACHE

    # Assert: Check that global profiles, standings, and refresh log are untouched and no transaction is left open.
    assert db_conn.in_transaction is False
    driver = get_driver(db_conn, "shared")
    assert driver is not None
    assert driver.given_name == "OldName"
    constructor = get_constructor(db_conn, "shared_team")
    assert constructor is not None
    assert constructor.name == "OldTeam"
    assert select_driver_standings(db_conn, season=2026) == [ds_old]
    assert get_refresh_log(db_conn, "driver_standings:2026") == stale_time


def _seed_race_and_result(db_conn, old_driver, old_constructor, stale_time):
    """Seed a circuit, a race and a baseline race result with its stale log."""
    # Setup: Seed circuit, race, and baseline results.
    circuit = Circuit(
        circuit_id="melbourne",
        url="http://m.com",
        circuit_name="Melbourne",
        lat=-37.8497,
        long=144.968,
        locality="Melbourne",
        country="Australia",
    )
    race = Race(
        season=2026,
        round=1,
        url="http://r.com",
        race_name="Melbourne GP",
        circuit=circuit,
        start=datetime.datetime(2026, 3, 8, 12, 0, tzinfo=datetime.UTC),
        fp1=None,
        fp2=None,
        fp3=None,
        qualifying=None,
        sprint=None,
        sprint_qualifying=None,
    )
    upsert_races(db_conn, [race])

    res_old = RaceResult(
        number=1,
        position=1,
        position_text="1",
        points=25.0,
        driver=old_driver,
        constructor=old_constructor,
        grid=1,
        laps=58,
        status="Finished",
        time_millis=None,
        time_str=None,
        fastest_lap=None,
    )
    upsert_race_results(db_conn, season=2026, round=1, results=[res_old])
    set_refresh_log(db_conn, "results:2026:1", stale_time, record_count=1)
    return res_old


async def _check_a_null_result_serves_stale(db_conn, jolpica_payload, mock_now, stale_time, res_old):
    """Refresh with a null positionText and check that the store serves the stale cache."""
    # Configure mock transport to return results payload with new profile info,
    # but a bad result entry with positionText=null (None) to trigger DB constraint failure.
    results_payload = copy.deepcopy(jolpica_payload("results"))
    results_list = results_payload["MRData"]["RaceTable"]["Races"][0]["Results"]
    results_list[0]["Driver"]["driverId"] = "shared"
    results_list[0]["Driver"]["givenName"] = "NewNameFromFailedRefreshResults"
    results_list[0]["Driver"]["familyName"] = "NewFamilyResults"
    results_list[0]["Constructor"]["constructorId"] = "shared_team"
    results_list[0]["Constructor"]["name"] = "NewTeamResults"
    results_list[0]["positionText"] = None

    def results_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=results_payload)

    client2 = JolpicaClient(transport=wrap_transport(results_handler))
    store2 = SeasonStore(db_conn, client2, now=lambda: mock_now)

    # iter15 re-pin: the parse boundary rejects the null field -> stale-serve.
    result2 = await store2.get_race_results(season=2026, round=1)
    assert result2.source is Source.STALE_CACHE

    # Assert: Check that global profiles, race results, and refresh log are untouched and no transaction is left open.
    assert db_conn.in_transaction is False
    driver2 = get_driver(db_conn, "shared")
    assert driver2 is not None
    assert driver2.given_name == "OldName"
    constructor2 = get_constructor(db_conn, "shared_team")
    assert constructor2 is not None
    assert constructor2.name == "OldTeam"
    assert select_race_results(db_conn, season=2026, round=1) == [res_old]
    assert get_refresh_log(db_conn, "results:2026:1") == stale_time


@pytest.mark.asyncio
async def test_store_cross_helper_atomicity(db_conn, jolpica_payload) -> None:
    """Verify that a SeasonStore refresh failure leaves global profiles and logs untouched.

    iter15 re-pin (CARRY-POSITION-TEXT): present-but-null required strings now fail
    the PARSE boundary (DataParseError -> stale-serve) instead of reaching SQLite,
    so the store degrades to STALE_CACHE while all cached state stays untouched.
    DB-level rollback atomicity remains covered by the transactional tests in
    tests/test_db.py.
    """
    # --- 1. Driver Standings Store Atomicity ---
    mock_now = datetime.datetime(2026, 6, 9, 10, 0, tzinfo=datetime.UTC)
    old_driver, old_constructor, ds_old, stale_time = _seed_old_profiles_and_standing(db_conn)

    await _check_a_null_standing_serves_stale(db_conn, jolpica_payload, mock_now, stale_time, ds_old)

    # --- 2. Race Results Store Atomicity ---
    res_old = _seed_race_and_result(db_conn, old_driver, old_constructor, stale_time)

    await _check_a_null_result_serves_stale(db_conn, jolpica_payload, mock_now, stale_time, res_old)


async def test_null_position_text_degrades_to_stale_serve(db_conn, jolpica_payload):
    """iter15 CARRY-POSITION-TEXT: present-but-null strings hit the parse boundary,
    so the store degrades to stale-serve instead of raising sqlite3.IntegrityError."""
    good = jolpica_payload("driverstandings")
    # Seed the cache with good data marked stale.
    drivers = parse_driver_standings(good)
    upsert_driver_standings(db_conn, 2026, drivers)
    set_refresh_log(
        db_conn,
        "driver_standings:2026",
        datetime.datetime(2026, 6, 7, 8, 0, tzinfo=datetime.UTC),
        record_count=len(drivers),
    )

    evil = copy.deepcopy(good)
    evil["MRData"]["StandingsTable"]["StandingsLists"][0]["DriverStandings"][0]["positionText"] = None

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=evil)

    client = JolpicaClient(transport=wrap_transport(handler))
    store = SeasonStore(db_conn, client, now=lambda: datetime.datetime(2026, 6, 9, 14, 30, tzinfo=datetime.UTC))
    result = await store.get_driver_standings(2026)
    assert result.source is Source.STALE_CACHE
    await client.aclose()
