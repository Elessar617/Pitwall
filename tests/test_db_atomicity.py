import datetime
import sqlite3
from dataclasses import replace
from typing import cast

import pytest

from pitwall.cache.db import (
    get_constructor,
    get_driver,
    get_refresh_log,
    select_constructor_standings,
    select_constructors,
    select_driver_standings,
    select_drivers,
    select_race_results,
    select_races,
    set_refresh_log,
    upsert_constructor_standings,
    upsert_constructors,
    upsert_driver_standings,
    upsert_drivers,
    upsert_race_results,
    upsert_races,
)
from pitwall.models import Circuit, Constructor, ConstructorStanding, Driver, DriverStanding, Race, RaceResult


def _baseline_people(db_conn):
    """Seed two drivers and two constructors."""
    driver_1 = Driver(
        driver_id="driver1",
        permanent_number=1,
        code="DR1",
        url="http://d1.com",
        given_name="Driver",
        family_name="One",
        date_of_birth=datetime.date(1990, 1, 1),
        nationality="British",
    )
    driver_2 = Driver(
        driver_id="driver2",
        permanent_number=2,
        code="DR2",
        url="http://d2.com",
        given_name="Driver",
        family_name="Two",
        date_of_birth=datetime.date(1990, 1, 2),
        nationality="French",
    )
    upsert_drivers(db_conn, [driver_1, driver_2])

    team_1 = Constructor(constructor_id="team1", url="http://t1.com", name="Team One", nationality="British")
    team_2 = Constructor(constructor_id="team2", url="http://t2.com", name="Team Two", nationality="French")
    upsert_constructors(db_conn, [team_1, team_2])
    return driver_1, driver_2, team_1, team_2


def _baseline_races():
    """Build two races on one circuit."""
    circuit = Circuit(
        circuit_id="melbourne",
        url="http://m.com",
        circuit_name="Melbourne",
        lat=-37.8497,
        long=144.968,
        locality="Melbourne",
        country="Australia",
    )
    race_1 = Race(
        season=2026,
        round=1,
        url="http://r1.com",
        race_name="GP 1",
        circuit=circuit,
        start=datetime.datetime(2026, 3, 8, 4, 0, tzinfo=datetime.UTC),
        fp1=None,
        fp2=None,
        fp3=None,
        qualifying=None,
        sprint=None,
        sprint_qualifying=None,
    )
    race_2 = Race(
        season=2026,
        round=2,
        url="http://r2.com",
        race_name="GP 2",
        circuit=circuit,
        start=datetime.datetime(2026, 3, 15, 4, 0, tzinfo=datetime.UTC),
        fp1=None,
        fp2=None,
        fp3=None,
        qualifying=None,
        sprint=None,
        sprint_qualifying=None,
    )
    return race_1, race_2


def _check_races_refresh_is_atomic(db_conn, race_1, race_2):
    """Fail a races refresh and check that the old races stay."""
    upsert_races(db_conn, [race_1])
    assert select_races(db_conn, season=2026) == [race_1]

    bad_race = replace(race_2, race_name=None)
    with pytest.raises(sqlite3.Error):
        upsert_races(db_conn, [race_1, bad_race], season=2026)

    assert db_conn.in_transaction is False
    assert select_races(db_conn, season=2026) == [race_1]
    db_conn.commit()
    assert select_races(db_conn, season=2026) == [race_1]


def _check_drivers_refresh_is_atomic(db_conn, driver_1, driver_2):
    """Fail a drivers refresh and check that the old drivers stay."""
    upsert_drivers(db_conn, [driver_1], season=2026)
    assert select_drivers(db_conn, season=2026) == [driver_1]

    bad_driver = replace(driver_2, given_name=None)
    with pytest.raises(sqlite3.Error):
        upsert_drivers(db_conn, [driver_1, bad_driver], season=2026)

    assert db_conn.in_transaction is False
    assert select_drivers(db_conn, season=2026) == [driver_1]
    db_conn.commit()
    assert select_drivers(db_conn, season=2026) == [driver_1]


def _check_constructors_refresh_is_atomic(db_conn, team_1, team_2):
    """Fail a constructors refresh and check that the old constructors stay."""
    upsert_constructors(db_conn, [team_1], season=2026)
    assert select_constructors(db_conn, season=2026) == [team_1]

    bad_constructor = replace(team_2, name=None)
    with pytest.raises(sqlite3.Error):
        upsert_constructors(db_conn, [team_1, bad_constructor], season=2026)

    assert db_conn.in_transaction is False
    assert select_constructors(db_conn, season=2026) == [team_1]
    db_conn.commit()
    assert select_constructors(db_conn, season=2026) == [team_1]


def _check_race_results_refresh_is_atomic(db_conn, race_1, driver_1, driver_2, team_1, team_2):
    """Fail a race results refresh and check that the old results stay."""
    upsert_races(db_conn, [race_1])
    res_1 = RaceResult(
        number=1,
        position=1,
        position_text="1",
        points=25.0,
        driver=driver_1,
        constructor=team_1,
        grid=1,
        laps=58,
        status="Finished",
        time_millis=None,
        time_str=None,
        fastest_lap=None,
    )
    res_2 = RaceResult(
        number=2,
        position=2,
        position_text="2",
        points=18.0,
        driver=driver_2,
        constructor=team_2,
        grid=2,
        laps=58,
        status="Finished",
        time_millis=None,
        time_str=None,
        fastest_lap=None,
    )
    upsert_race_results(db_conn, season=2026, round=1, results=[res_1])
    assert select_race_results(db_conn, season=2026, round=1) == [res_1]

    bad_res = replace(res_2, position_text=None)
    with pytest.raises(sqlite3.Error):
        upsert_race_results(db_conn, season=2026, round=1, results=[res_1, bad_res])

    assert db_conn.in_transaction is False
    assert select_race_results(db_conn, season=2026, round=1) == [res_1]
    db_conn.commit()
    assert select_race_results(db_conn, season=2026, round=1) == [res_1]


def _check_driver_standings_refresh_is_atomic(db_conn, driver_1, driver_2, team_1, team_2):
    """Fail a driver standings refresh and check that the old standings stay."""
    ds_1 = DriverStanding(position=1, position_text="1", points=25.0, wins=1, driver=driver_1, constructors=[team_1])
    ds_2 = DriverStanding(position=2, position_text="2", points=18.0, wins=0, driver=driver_2, constructors=[team_2])
    upsert_driver_standings(db_conn, season=2026, standings=[ds_1])
    assert select_driver_standings(db_conn, season=2026) == [ds_1]

    bad_ds = replace(ds_2, position_text=None)
    with pytest.raises(sqlite3.Error):
        upsert_driver_standings(db_conn, season=2026, standings=[ds_1, bad_ds])

    assert db_conn.in_transaction is False
    assert select_driver_standings(db_conn, season=2026) == [ds_1]
    db_conn.commit()
    assert select_driver_standings(db_conn, season=2026) == [ds_1]


def _check_constructor_standings_refresh_is_atomic(db_conn, team_1, team_2):
    """Fail a constructor standings refresh and check that the old standings stay."""
    cs_1 = ConstructorStanding(position=1, position_text="1", points=25.0, wins=1, constructor=team_1)
    cs_2 = ConstructorStanding(position=2, position_text="2", points=18.0, wins=0, constructor=team_2)
    upsert_constructor_standings(db_conn, season=2026, standings=[cs_1])
    assert select_constructor_standings(db_conn, season=2026) == [cs_1]

    bad_cs = replace(cs_2, position_text=None)
    with pytest.raises(sqlite3.Error):
        upsert_constructor_standings(db_conn, season=2026, standings=[cs_1, bad_cs])

    assert db_conn.in_transaction is False
    assert select_constructor_standings(db_conn, season=2026) == [cs_1]
    assert select_constructor_standings(db_conn, season=2026) == [cs_1]
    db_conn.commit()
    assert select_constructor_standings(db_conn, season=2026) == [cs_1]


def test_mid_refresh_atomicity_all_scopes(db_conn) -> None:
    """Verify atomicity of all scope-refresh helpers upon mid-refresh failure."""
    # Setup baseline entities
    driver_1, driver_2, team_1, team_2 = _baseline_people(db_conn)

    race_1, race_2 = _baseline_races()

    # --- 1. Races ---
    _check_races_refresh_is_atomic(db_conn, race_1, race_2)

    # --- 2. Drivers ---
    _check_drivers_refresh_is_atomic(db_conn, driver_1, driver_2)

    # --- 3. Constructors ---
    _check_constructors_refresh_is_atomic(db_conn, team_1, team_2)

    # --- 4. Race Results ---
    _check_race_results_refresh_is_atomic(db_conn, race_1, driver_1, driver_2, team_1, team_2)

    # --- 5. Driver Standings ---
    _check_driver_standings_refresh_is_atomic(db_conn, driver_1, driver_2, team_1, team_2)

    # --- 6. Constructor Standings ---
    _check_constructor_standings_refresh_is_atomic(db_conn, team_1, team_2)


def _seed_old_profiles_and_standing(db_conn):
    """Seed shared profiles named OldName and OldTeam, with one driver standing and its log."""
    # Invariant: Seeding initial shared profiles (OldName, OldTeam) and a driver standing entry.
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
    set_refresh_log(
        db_conn, "driver_standings:2026", datetime.datetime(2026, 6, 8, 10, 0, tzinfo=datetime.UTC), record_count=1
    )
    return old_driver, old_constructor, ds_old


def _check_failed_standings_refresh_rolls_back(db_conn, old_driver, old_constructor, ds_old):
    """Fail a driver standings refresh and check that the profiles, the standing and the log stay."""
    # Act: Refresh payload carries new profile names but fails inside target scope due to violating NOT NULL.
    new_driver = replace(old_driver, given_name="NewNameFromFailedRefresh")
    new_constructor = replace(old_constructor, name="NewTeam")

    ds_bad = DriverStanding(
        position=2,
        position_text=cast(str, None),  # Violates NOT NULL constraint in driver_standings
        points=20.0,
        wins=2,
        driver=new_driver,
        constructors=[new_constructor],
    )

    with pytest.raises(sqlite3.Error):
        upsert_driver_standings(db_conn, season=2026, standings=[ds_bad])

    # Assert: Check that global profiles, standings, and refresh log are untouched and no transaction remains open.
    assert db_conn.in_transaction is False
    driver = get_driver(db_conn, "shared")
    assert driver is not None
    assert driver.given_name == "OldName"
    constructor = get_constructor(db_conn, "shared_team")
    assert constructor is not None
    assert constructor.name == "OldTeam"
    assert select_driver_standings(db_conn, season=2026) == [ds_old]
    assert get_refresh_log(db_conn, "driver_standings:2026") == datetime.datetime(
        2026, 6, 8, 10, 0, tzinfo=datetime.UTC
    )


def _seed_race_and_result(db_conn, old_driver, old_constructor):
    """Seed a circuit, a race and a baseline race result with its log."""
    # Setup: Seed circuit, race, and baseline race result.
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
    set_refresh_log(
        db_conn, "results:2026:1", datetime.datetime(2026, 6, 8, 10, 0, tzinfo=datetime.UTC), record_count=1
    )
    return res_old


def _check_failed_results_refresh_rolls_back(db_conn, old_driver, old_constructor, res_old):
    """Fail a race results refresh and check that the profiles, the result and the log stay."""
    # Act: Refresh payload carries new profile names but fails inside target scope due to violating NOT NULL.
    new_driver2 = replace(old_driver, given_name="NewNameFromFailedRefreshResults")
    new_constructor2 = replace(old_constructor, name="NewTeamResults")

    res_bad = RaceResult(
        number=2,
        position=2,
        position_text=cast(str, None),  # Violates NOT NULL constraint in race_results
        points=18.0,
        driver=new_driver2,
        constructor=new_constructor2,
        grid=2,
        laps=58,
        status="Finished",
        time_millis=None,
        time_str=None,
        fastest_lap=None,
    )

    with pytest.raises(sqlite3.Error):
        upsert_race_results(db_conn, season=2026, round=1, results=[res_bad])

    # Assert: Check that global profiles, race results, and refresh log are untouched and no transaction remains open.
    assert db_conn.in_transaction is False
    driver2 = get_driver(db_conn, "shared")
    assert driver2 is not None
    assert driver2.given_name == "OldName"
    constructor2 = get_constructor(db_conn, "shared_team")
    assert constructor2 is not None
    assert constructor2.name == "OldTeam"
    assert select_race_results(db_conn, season=2026, round=1) == [res_old]
    assert get_refresh_log(db_conn, "results:2026:1") == datetime.datetime(2026, 6, 8, 10, 0, tzinfo=datetime.UTC)


def test_cross_helper_atomicity(db_conn) -> None:
    """Verify that a driver-standings or race-results refresh failure leaves global profiles and logs untouched.

    Assumption: The driver/constructor tables are shared globally across seasons/rounds, while
    standings and results are scoped. If a scoped refresh fails (e.g. database NOT NULL constraint),
    any modifications to the global profile tables within that refresh must be rolled back.
    Failure Mode: IntegrityError (sqlite3.Error) is raised and connection has no open transaction.
    """
    # --- 1. Driver Standings Atomicity ---
    old_driver, old_constructor, ds_old = _seed_old_profiles_and_standing(db_conn)

    _check_failed_standings_refresh_rolls_back(db_conn, old_driver, old_constructor, ds_old)

    # --- 2. Race Results Atomicity ---
    res_old = _seed_race_and_result(db_conn, old_driver, old_constructor)

    _check_failed_results_refresh_rolls_back(db_conn, old_driver, old_constructor, res_old)
