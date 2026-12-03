import datetime

from pitwall.cache.db import (
    select_constructor_standings,
    select_constructors,
    select_driver_standings,
    select_drivers,
    select_race_results,
    select_races,
    upsert_constructor_standings,
    upsert_constructors,
    upsert_driver_standings,
    upsert_drivers,
    upsert_race_results,
    upsert_races,
)
from pitwall.models import Circuit, Constructor, ConstructorStanding, Driver, DriverStanding, Race, RaceResult


def _seed_people(conn):
    """Seed three drivers and three constructors."""
    alpha = Driver(
        driver_id="alpha",
        permanent_number=1,
        code="ALP",
        url="http://a.com",
        given_name="Alpha",
        family_name="Driver",
        date_of_birth=datetime.date(1990, 1, 1),
        nationality="British",
    )
    beta = Driver(
        driver_id="beta",
        permanent_number=2,
        code="BET",
        url="http://b.com",
        given_name="Beta",
        family_name="Driver",
        date_of_birth=datetime.date(1990, 1, 1),
        nationality="French",
    )
    gamma = Driver(
        driver_id="gamma",
        permanent_number=3,
        code="GAM",
        url="http://g.com",
        given_name="Gamma",
        family_name="Driver",
        date_of_birth=datetime.date(1990, 1, 1),
        nationality="German",
    )
    upsert_drivers(conn, [alpha, beta, gamma])

    team_a = Constructor(constructor_id="team_a", url="http://a.com", name="Team A", nationality="British")
    team_b = Constructor(constructor_id="team_b", url="http://b.com", name="Team B", nationality="French")
    team_c = Constructor(constructor_id="team_c", url="http://c.com", name="Team C", nationality="German")
    upsert_constructors(conn, [team_a, team_b, team_c])
    return alpha, beta, gamma, team_a, team_b, team_c


def _seed_races(conn):
    """Seed two races of 2026, so that results and standings have a race to refer to."""
    circuit = Circuit(
        circuit_id="melbourne",
        url="http://m.com",
        circuit_name="Melbourne",
        lat=-37.8497,
        long=144.968,
        locality="Melbourne",
        country="Australia",
    )
    race_2026_1 = Race(
        season=2026,
        round=1,
        url="http://r.com",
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
    race_2026_2 = Race(
        season=2026,
        round=2,
        url="http://r.com",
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
    upsert_races(conn, [race_2026_1, race_2026_2])


def _check_drivers_scope_refresh(conn, alpha, beta, gamma):
    """Refresh the drivers of one season and check the other season stays."""
    upsert_drivers(conn, [gamma], season=2025)
    upsert_drivers(conn, [alpha, beta], season=2026)
    assert sorted([d.driver_id for d in select_drivers(conn, season=2026)]) == ["alpha", "beta"]
    upsert_drivers(conn, [alpha], season=2026)
    assert [d.driver_id for d in select_drivers(conn, season=2026)] == ["alpha"]
    assert [d.driver_id for d in select_drivers(conn, season=2025)] == ["gamma"]


def _check_constructors_scope_refresh(conn, team_a, team_b, team_c):
    """Refresh the constructors of one season and check the other season stays."""
    upsert_constructors(conn, [team_c], season=2025)
    upsert_constructors(conn, [team_a, team_b], season=2026)
    assert sorted([c.constructor_id for c in select_constructors(conn, season=2026)]) == ["team_a", "team_b"]
    upsert_constructors(conn, [team_a], season=2026)
    assert [c.constructor_id for c in select_constructors(conn, season=2026)] == ["team_a"]
    assert [c.constructor_id for c in select_constructors(conn, season=2025)] == ["team_c"]


def _check_race_results_scope_refresh(conn, alpha, beta, gamma, team_a, team_b, team_c):
    """Refresh the results of one round and check the other round stays."""
    res_alpha = RaceResult(
        number=1,
        position=1,
        position_text="1",
        points=25.0,
        driver=alpha,
        constructor=team_a,
        grid=1,
        laps=58,
        status="Finished",
        time_millis=None,
        time_str=None,
        fastest_lap=None,
    )
    res_beta = RaceResult(
        number=2,
        position=2,
        position_text="2",
        points=18.0,
        driver=beta,
        constructor=team_b,
        grid=2,
        laps=58,
        status="Finished",
        time_millis=None,
        time_str=None,
        fastest_lap=None,
    )
    res_gamma = RaceResult(
        number=3,
        position=3,
        position_text="3",
        points=15.0,
        driver=gamma,
        constructor=team_c,
        grid=3,
        laps=58,
        status="Finished",
        time_millis=None,
        time_str=None,
        fastest_lap=None,
    )

    upsert_race_results(conn, season=2026, round=2, results=[res_gamma])
    upsert_race_results(conn, season=2026, round=1, results=[res_alpha, res_beta])
    assert sorted([r.driver.driver_id for r in select_race_results(conn, season=2026, round=1)]) == ["alpha", "beta"]
    upsert_race_results(conn, season=2026, round=1, results=[res_alpha])
    assert [r.driver.driver_id for r in select_race_results(conn, season=2026, round=1)] == ["alpha"]
    assert [r.driver.driver_id for r in select_race_results(conn, season=2026, round=2)] == ["gamma"]


def _check_driver_standings_scope_refresh(conn, alpha, beta, gamma, team_a, team_b, team_c):
    """Refresh the driver standings of one season and check the other season stays."""
    ds_alpha = DriverStanding(position=1, position_text="1", points=25.0, wins=1, driver=alpha, constructors=[team_a])
    ds_beta = DriverStanding(position=2, position_text="2", points=18.0, wins=0, driver=beta, constructors=[team_b])
    ds_gamma = DriverStanding(position=3, position_text="3", points=15.0, wins=0, driver=gamma, constructors=[team_c])

    upsert_driver_standings(conn, season=2025, standings=[ds_gamma])
    upsert_driver_standings(conn, season=2026, standings=[ds_alpha, ds_beta])
    assert sorted([s.driver.driver_id for s in select_driver_standings(conn, season=2026)]) == ["alpha", "beta"]
    upsert_driver_standings(conn, season=2026, standings=[ds_alpha])
    assert [s.driver.driver_id for s in select_driver_standings(conn, season=2026)] == ["alpha"]
    assert [s.driver.driver_id for s in select_driver_standings(conn, season=2025)] == ["gamma"]


def _check_constructor_standings_scope_refresh(conn, team_a, team_b, team_c):
    """Refresh the constructor standings of one season and check the other season stays."""
    cs_team_a = ConstructorStanding(position=1, position_text="1", points=25.0, wins=1, constructor=team_a)
    cs_team_b = ConstructorStanding(position=2, position_text="2", points=18.0, wins=0, constructor=team_b)
    cs_team_c = ConstructorStanding(position=3, position_text="3", points=15.0, wins=0, constructor=team_c)

    upsert_constructor_standings(conn, season=2025, standings=[cs_team_c])
    upsert_constructor_standings(conn, season=2026, standings=[cs_team_a, cs_team_b])
    assert sorted([s.constructor.constructor_id for s in select_constructor_standings(conn, season=2026)]) == [
        "team_a",
        "team_b",
    ]
    upsert_constructor_standings(conn, season=2026, standings=[cs_team_a])
    assert [s.constructor.constructor_id for s in select_constructor_standings(conn, season=2026)] == ["team_a"]
    assert [s.constructor.constructor_id for s in select_constructor_standings(conn, season=2025)] == ["team_c"]


def test_shrunken_scope_refresh_replaces_entire_scope(db_conn) -> None:
    """Verify that whole-scope refreshes remove rows absent from the latest payload, while leaving other scopes untouched."""
    # Invariant: Refreshing a scope (e.g. drivers, constructors, race results, standings)
    # must replace all entries for that specific scope in the database with the new payload,
    # ensuring no stale records remain, while preserving entries in other scopes (e.g. other seasons/rounds).
    conn = db_conn

    # Setup drivers and constructors globally
    alpha, beta, gamma, team_a, team_b, team_c = _seed_people(conn)

    # We need races in database to associate results/standings referential integrity
    _seed_races(conn)

    # 1. DRIVERS SCOPE
    _check_drivers_scope_refresh(conn, alpha, beta, gamma)

    # 2. CONSTRUCTORS SCOPE
    _check_constructors_scope_refresh(conn, team_a, team_b, team_c)

    # 3. RACE RESULTS SCOPE
    _check_race_results_scope_refresh(conn, alpha, beta, gamma, team_a, team_b, team_c)

    # 4. DRIVER STANDINGS SCOPE
    _check_driver_standings_scope_refresh(conn, alpha, beta, gamma, team_a, team_b, team_c)

    # 5. CONSTRUCTOR STANDINGS SCOPE
    _check_constructor_standings_scope_refresh(conn, team_a, team_b, team_c)


def test_upsert_races_replace_semantics(db_conn) -> None:
    """Verify that upsert_races replaces the schedule scope for the season."""
    import datetime

    from pitwall.models import Circuit, Race

    circuit = Circuit(
        circuit_id="melbourne",
        url="http://m.com",
        circuit_name="Melbourne",
        lat=-37.8497,
        long=144.968,
        locality="Melbourne",
        country="Australia",
    )
    round1 = Race(
        season=2026,
        round=1,
        url="http://r.com",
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
    round2 = Race(
        season=2026,
        round=2,
        url="http://r.com",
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

    # 1. Refresh [round1, round2]
    upsert_races(db_conn, [round1, round2])
    assert select_races(db_conn, season=2026) == [round1, round2]

    # 2. then [round1] leaves exactly [round1]
    upsert_races(db_conn, [round1])
    assert select_races(db_conn, season=2026) == [round1]

    # 3. an empty schedule refresh leaves zero race rows
    upsert_races(db_conn, [], season=2026)
    assert select_races(db_conn, season=2026) == []
