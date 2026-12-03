import random
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from pitwall.cache.db import (
    connect,
    get_constructor,
    get_driver,
    init_schema,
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
from pitwall.models import (
    parse_constructor_standings,
    parse_constructors,
    parse_driver_standings,
    parse_drivers,
    parse_races,
    parse_results,
)


def test_init_schema_idempotency(tmp_path: Path) -> None:
    """AC-10: Schema initialization is idempotent and maintains versioning invariants.

    Invariant: Repeated initialization on a single connection must not fail,
    raise tables-already-exist exceptions, or alter the target schema version (user_version = 1).
    """
    db_file = tmp_path / "pitwall.db"
    conn = connect(str(db_file))
    try:
        # Assert initial schema creation is successful
        init_schema(conn)

        # Assert repeated schema creation does not error
        init_schema(conn)

        cursor = conn.cursor()
        cursor.execute("PRAGMA user_version;")
        version = cursor.fetchone()[0]
        cursor.close()

        assert version == 1
    finally:
        # Ownership & Lifetime: Explicitly close connection to prevent unclosed connection warnings.
        conn.close()


def _check_races_round_trip(conn, jolpica_payload):
    """Check the races: round trip and in-place update."""
    # --- 1. Races ---
    races = parse_races(jolpica_payload("races"))
    upsert_races(conn, races)
    selected_races = select_races(conn, season=2026)
    assert len(selected_races) == len(races)
    assert selected_races == races

    # Modify FP1 time on the first race (frozen model, so replace is used)
    modified_race = replace(races[0], url="https://updated-race-url.com")
    upsert_races(conn, [modified_race, *races[1:]])
    selected_races_after = select_races(conn, season=2026)
    assert len(selected_races_after) == len(races)
    assert selected_races_after[0].url == "https://updated-race-url.com"


def _check_drivers_round_trip(conn, jolpica_payload):
    """Check the drivers: round trip and in-place update."""
    # --- 2. Drivers ---
    drivers = parse_drivers(jolpica_payload("drivers"))
    upsert_drivers(conn, drivers)
    selected_drivers = select_drivers(conn)
    assert len(selected_drivers) == len(drivers)
    # Compare sorted by driver_id to avoid ordering issues
    assert sorted(selected_drivers, key=lambda d: d.driver_id) == sorted(drivers, key=lambda d: d.driver_id)

    modified_driver = replace(drivers[0], given_name="SurgicallyUpdatedName")
    upsert_drivers(conn, [modified_driver])
    selected_drivers_after = select_drivers(conn)
    assert len(selected_drivers_after) == len(drivers)
    retrieved_modified_driver = get_driver(conn, modified_driver.driver_id)
    assert retrieved_modified_driver is not None
    assert retrieved_modified_driver.given_name == "SurgicallyUpdatedName"


def _check_constructors_round_trip(conn, jolpica_payload):
    """Check the constructors: round trip and in-place update."""
    # --- 3. Constructors ---
    constructors = parse_constructors(jolpica_payload("constructors"))
    upsert_constructors(conn, constructors)
    selected_constructors = select_constructors(conn)
    assert len(selected_constructors) == len(constructors)
    assert sorted(selected_constructors, key=lambda c: c.constructor_id) == sorted(
        constructors, key=lambda c: c.constructor_id
    )

    modified_constructor = replace(constructors[0], name="SurgicallyUpdatedConstructor")
    upsert_constructors(conn, [modified_constructor])
    selected_constructors_after = select_constructors(conn)
    assert len(selected_constructors_after) == len(constructors)
    retrieved_modified_constructor = get_constructor(conn, modified_constructor.constructor_id)
    assert retrieved_modified_constructor is not None
    assert retrieved_modified_constructor.name == "SurgicallyUpdatedConstructor"


def _check_driver_standings_round_trip(conn, jolpica_payload):
    """Check the driver standings: round trip and in-place update."""
    # --- 4. Driver Standings ---
    # Standings have foreign keys referencing drivers and constructors.
    # Because referential integrity is enabled (PRAGMA foreign_keys), upsert_drivers and
    # upsert_constructors must run first.
    standings = parse_driver_standings(jolpica_payload("driverstandings"))
    upsert_driver_standings(conn, season=2026, standings=standings)
    selected_standings = select_driver_standings(conn, season=2026)
    assert len(selected_standings) == len(standings)
    assert selected_standings == standings

    modified_standing = replace(standings[0], points=999.5)
    upsert_driver_standings(conn, season=2026, standings=[modified_standing, *standings[1:]])
    selected_standings_after = select_driver_standings(conn, season=2026)
    assert len(selected_standings_after) == len(standings)
    assert selected_standings_after[0].points == 999.5


def _check_constructor_standings_round_trip(conn, jolpica_payload):
    """Check the constructor standings: round trip and in-place update."""
    # --- 5. Constructor Standings ---
    c_standings = parse_constructor_standings(jolpica_payload("constructorstandings"))
    upsert_constructor_standings(conn, season=2026, standings=c_standings)
    selected_c_standings = select_constructor_standings(conn, season=2026)
    assert len(selected_c_standings) == len(c_standings)
    assert selected_c_standings == c_standings

    modified_c_standing = replace(c_standings[0], points=888.0)
    upsert_constructor_standings(conn, season=2026, standings=[modified_c_standing, *c_standings[1:]])
    selected_c_standings_after = select_constructor_standings(conn, season=2026)
    assert len(selected_c_standings_after) == len(c_standings)
    assert selected_c_standings_after[0].points == 888.0


def _check_race_results_round_trip(conn, jolpica_payload):
    """Check the race results: round trip and in-place update."""
    # --- 6. Race Results ---
    results = parse_results(jolpica_payload("results"))
    upsert_race_results(conn, season=2026, round=1, results=results)
    selected_results = select_race_results(conn, season=2026, round=1)
    assert len(selected_results) == len(results)
    assert selected_results == results

    modified_result = replace(results[0], grid=99)
    upsert_race_results(conn, season=2026, round=1, results=[modified_result, *results[1:]])
    selected_results_after = select_race_results(conn, season=2026, round=1)
    assert len(selected_results_after) == len(results)
    assert selected_results_after[0].grid == 99


def test_entity_upsert_select_round_trip(db_conn, jolpica_payload) -> None:
    """AC-10: Per-entity upsert and select return identical model representation.

    Assumption: We parse real fixtures representing schedule (races), drivers, constructors,
    driver standings, constructor standings, and race results, and perform full serialization
    and deserialization cycles.
    Invariant: Re-upserting identical keys with modified fields performs in-place update,
    preserving total table row counts and returning modified data.
    """
    conn = db_conn

    _check_races_round_trip(conn, jolpica_payload)

    _check_drivers_round_trip(conn, jolpica_payload)

    _check_constructors_round_trip(conn, jolpica_payload)

    _check_driver_standings_round_trip(conn, jolpica_payload)

    _check_constructor_standings_round_trip(conn, jolpica_payload)

    _check_race_results_round_trip(conn, jolpica_payload)


def _check_the_driver_missing_from_standings(conn_1, drivers, standings):
    """Check that the profile query finds the driver that has no standing."""
    # Identify the standings-absent driver using python set arithmetic
    driver_ids_in_standings = {s.driver.driver_id for s in standings}
    driver_ids_in_drivers = {d.driver_id for d in drivers}
    absent_driver_ids = driver_ids_in_drivers - driver_ids_in_standings
    assert len(absent_driver_ids) == 1
    absent_driver_id = next(iter(absent_driver_ids))

    # Assert profile retrieval succeeds for the driver absent from standings
    absent_driver = get_driver(conn_1, absent_driver_id)
    assert absent_driver is not None
    assert absent_driver.driver_id == absent_driver_id


def _check_both_connections_select_the_same(conn_1, conn_2):
    """Check that both databases return the same drivers and standings."""
    # Select from both databases and verify identity representation
    selected_drivers_1 = select_drivers(conn_1)
    selected_drivers_2 = select_drivers(conn_2)

    selected_standings_1 = select_driver_standings(conn_1, season=2026)
    selected_standings_2 = select_driver_standings(conn_2, season=2026)

    # Lists must contain exactly the same objects, ordered identically (by PK)
    assert selected_drivers_1 == selected_drivers_2
    assert selected_standings_1 == selected_standings_2


def test_ac05_asymmetry_and_insertion_order_independence(tmp_path: Path, jolpica_payload) -> None:
    """AC-05: Id-keyed entity retrieval operates independently of list positions and asymmetry.

    Invariant: A driver present in drivers but absent from standings must be retrievable by profile query.
    Invariant: Standings lookups must be keyed on driver_id/constructor_id, not order index.
    Invariant: Shuffling the input insertion order produces identical retrieved collections.
    """
    db_file_1 = tmp_path / "pitwall_order_1.db"
    db_file_2 = tmp_path / "pitwall_order_2.db"

    # Ownership & Lifetime: Open both connections and guarantee teardown closing.
    conn_1 = connect(str(db_file_1))
    try:
        init_schema(conn_1)

        conn_2 = connect(str(db_file_2))
        try:
            init_schema(conn_2)

            drivers = parse_drivers(jolpica_payload("drivers"))
            standings = parse_driver_standings(jolpica_payload("driverstandings"))
            constructors = parse_constructors(jolpica_payload("constructors"))

            # 23 drivers but 22 standings rows in the F1 fixtures
            assert len(drivers) == 23
            assert len(standings) == 22

            # Pre-seed dependencies
            upsert_constructors(conn_1, constructors)
            upsert_drivers(conn_1, drivers)
            upsert_driver_standings(conn_1, season=2026, standings=standings)

            _check_the_driver_missing_from_standings(conn_1, drivers, standings)

            shuffled_drivers = list(drivers)
            shuffled_standings = list(standings)

            # Seed local random generator for deterministic shuffling in tests
            rng = random.Random(42)  # noqa: S311 - the seed is fixed and the shuffle has no security use
            rng.shuffle(shuffled_drivers)
            rng.shuffle(shuffled_standings)

            # Seed dependencies and shuffled lists
            upsert_constructors(conn_2, constructors)
            upsert_drivers(conn_2, shuffled_drivers)
            upsert_driver_standings(conn_2, season=2026, standings=shuffled_standings)

            _check_both_connections_select_the_same(conn_1, conn_2)
        finally:
            conn_2.close()
    finally:
        conn_1.close()


def _shared_id_records():
    """Build a driver and a constructor with the same id for the seasons 2025 and 2026."""
    import datetime

    from pitwall.models import Constructor, Driver

    driver_2025 = Driver(
        driver_id="shared_driver",
        permanent_number=1,
        code="SHA",
        url="http://shared.com",
        given_name="Season2025",
        family_name="Driver",
        date_of_birth=datetime.date(1990, 1, 1),
        nationality="British",
    )
    driver_2026 = Driver(
        driver_id="shared_driver",
        permanent_number=1,
        code="SHA",
        url="http://shared.com",
        given_name="Season2026",
        family_name="Driver",
        date_of_birth=datetime.date(1990, 1, 1),
        nationality="British",
    )

    constructor_2025 = Constructor(
        constructor_id="shared_constructor",
        url="http://shared.com",
        name="Season2025 Team",
        nationality="British",
    )
    constructor_2026 = Constructor(
        constructor_id="shared_constructor",
        url="http://shared.com",
        name="Season2026 Team",
        nationality="British",
    )
    return driver_2025, driver_2026, constructor_2025, constructor_2026


def test_season_roster_shared_ids_do_not_leak_or_delete_cross_season(db_conn) -> None:
    """Verify upserting same driver/constructor IDs in a newer season does not delete older season memberships."""
    # Invariant: Roster memberships are season-specific. Upserting a driver in season 2026
    # must not delete the driver's membership in season 2025, even if they share the same ID.
    conn = db_conn

    driver_2025, driver_2026, constructor_2025, constructor_2026 = _shared_id_records()

    # 1. Upsert season 2025 rosters
    upsert_drivers(conn, [driver_2025], season=2025)
    upsert_constructors(conn, [constructor_2025], season=2025)

    # Verify 2025 memberships are present
    assert [d.driver_id for d in select_drivers(conn, season=2025)] == ["shared_driver"]
    assert [c.constructor_id for c in select_constructors(conn, season=2025)] == ["shared_constructor"]

    # 2. Upsert season 2026 rosters
    upsert_drivers(conn, [driver_2026], season=2026)
    upsert_constructors(conn, [constructor_2026], season=2026)

    # Verify 2026 memberships are present
    assert [d.driver_id for d in select_drivers(conn, season=2026)] == ["shared_driver"]
    assert [c.constructor_id for c in select_constructors(conn, season=2026)] == ["shared_constructor"]

    # Invariant check: Verify 2025 memberships were NOT deleted or cascade deleted
    assert [d.driver_id for d in select_drivers(conn, season=2025)] == ["shared_driver"]
    assert [c.constructor_id for c in select_constructors(conn, season=2025)] == ["shared_constructor"]


class StandInConnection:
    """A connection whose first statement fails. It counts the calls to close."""

    def __init__(self, error: sqlite3.Error | None) -> None:
        self.error = error
        self.closed = 0

    def execute(self, sql: str) -> None:
        if self.error is not None:
            raise self.error

    def close(self) -> None:
        self.closed += 1


def test_a_failed_first_statement_closes_the_connection(monkeypatch, tmp_path):
    failure = sqlite3.OperationalError("disk I/O error")
    stand_in = StandInConnection(failure)
    monkeypatch.setattr("pitwall.cache.db.sqlite3.connect", lambda path: stand_in)

    with pytest.raises(sqlite3.OperationalError) as raised:
        connect(str(tmp_path / "pitwall.db"))

    assert raised.value is failure
    assert stand_in.closed == 1


def test_a_good_connection_stays_open(monkeypatch, tmp_path):
    stand_in = StandInConnection(None)
    monkeypatch.setattr("pitwall.cache.db.sqlite3.connect", lambda path: stand_in)

    assert connect(str(tmp_path / "pitwall.db")) is stand_in
    assert stand_in.closed == 0
