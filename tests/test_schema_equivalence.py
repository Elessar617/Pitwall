"""init_schema makes the same tables, indexes and statement text as before the table of statements.

The two JSON files hold the rows of sqlite_master that the earlier init_schema made. SQLite stores the
statement text as written, so one changed space changes a row.
"""

import json
import sqlite3
from pathlib import Path

import pytest

from pitwall.cache.db import init_schema

FIXTURES = Path(__file__).parent / "fixtures" / "schema"
LEGACY_REFRESH_LOG = "CREATE TABLE refresh_log (scope TEXT PRIMARY KEY, fetched_at TEXT NOT NULL)"
MASTER_QUERY = "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY rowid"


def _golden(name: str) -> list[list[str | None]]:
    return json.loads((FIXTURES / f"sqlite_master_{name}.json").read_text(encoding="utf-8"))


def _master_rows(conn: sqlite3.Connection) -> list[list[str | None]]:
    return [list(row) for row in conn.execute(MASTER_QUERY).fetchall()]


@pytest.fixture
def conn():
    connection = sqlite3.connect(":memory:")
    yield connection
    connection.close()


def test_init_schema_makes_the_same_sqlite_master_rows(conn):
    init_schema(conn)

    assert _master_rows(conn) == _golden("fresh")


def test_init_schema_upgrades_an_old_refresh_log_the_same_way(conn):
    conn.execute(LEGACY_REFRESH_LOG)

    init_schema(conn)

    assert _master_rows(conn) == _golden("legacy")


def test_init_schema_twice_changes_nothing(conn):
    init_schema(conn)
    init_schema(conn)

    assert _master_rows(conn) == _golden("fresh")


def test_init_schema_sets_user_version_1(conn):
    init_schema(conn)

    assert conn.execute("PRAGMA user_version").fetchone() == (1,)


def test_init_schema_turns_foreign_keys_on(conn):
    assert conn.execute("PRAGMA foreign_keys").fetchone() == (0,)

    init_schema(conn)

    assert conn.execute("PRAGMA foreign_keys").fetchone() == (1,)
