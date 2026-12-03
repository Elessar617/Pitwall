"""A value that SQLite cannot store gives sqlite3.DataError, and the cache keeps its old rows."""

import copy
import datetime
import json
import sqlite3
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from conftest import wrap_transport
from test_cache_bad_constructor_ids import SEASON

from pitwall.api.jolpica import JolpicaClient
from pitwall.app import PitwallApp
from pitwall.cache import entities
from pitwall.cache.db import select_races
from pitwall.cache.store import SeasonStore
from pitwall.config import AppConfig

ERROR_TEXT = "a value does not fit in the cache"
OVER_64_BITS = 2**63
LARGEST_64_BITS = 2**63 - 1
LONE_SURROGATE = "\ud800"
FIXED_NOW = datetime.datetime(2026, 6, 9, 14, 30, tzinfo=datetime.UTC)
ROUND = 6
RACES = ("MRData", "RaceTable", "Races")
DRIVER_STANDINGS = ("MRData", "StandingsTable", "StandingsLists", 0, "DriverStandings", -1)
CONSTRUCTOR_STANDINGS = ("MRData", "StandingsTable", "StandingsLists", 0, "ConstructorStandings", -1)
RESULTS = ("MRData", "RaceTable", "Races", 0, "Results", -1)
DRIVERS = ("MRData", "DriverTable", "Drivers", -1)
CONSTRUCTORS = ("MRData", "ConstructorTable", "Constructors", -1)

# Each entry: the fixture name, the path to the last record, and the field that the getter stores.
NUMBER_FIELDS = {
    "schedule": ("races", (*RACES, -1), "round"),
    "driver_standings": ("driverstandings", DRIVER_STANDINGS, "wins"),
    "constructor_standings": ("constructorstandings", CONSTRUCTOR_STANDINGS, "wins"),
    "results": ("results", RESULTS, "grid"),
    "drivers": ("drivers", DRIVERS, "permanentNumber"),
}
TEXT_FIELDS = {
    "schedule": ("races", (*RACES, -1), "raceName"),
    "driver_standings": ("driverstandings", (*DRIVER_STANDINGS, "Driver"), "givenName"),
    "constructor_standings": ("constructorstandings", (*CONSTRUCTOR_STANDINGS, "Constructor"), "name"),
    "results": ("results", RESULTS, "status"),
    "drivers": ("drivers", DRIVERS, "givenName"),
    "constructors": ("constructors", CONSTRUCTORS, "name"),
}
# The transport picks an answer by a part of the request path.
OVERRIDE_KEYS = {"drivers": "/drivers/", "constructors": "/constructors/"}
GETTERS: dict[str, Callable[[SeasonStore], Any]] = {
    "schedule": lambda store: store.get_schedule(SEASON),
    "driver_standings": lambda store: store.get_driver_standings(SEASON),
    "constructor_standings": lambda store: store.get_constructor_standings(SEASON),
    "results": lambda store: store.get_race_results(SEASON, ROUND),
    "drivers": lambda store: store.get_drivers(SEASON),
    "constructors": lambda store: store.get_constructors(SEASON),
}


def changed(loader, spec: tuple[str, tuple, str], value: Any) -> dict[str, Any]:
    """Give the override for one fixture: its last record has the value in the field."""
    name, path, field = spec
    payload = copy.deepcopy(loader(name))
    node: Any = payload
    for step in path:
        node = node[step]
    node[field] = value
    return {OVERRIDE_KEYS.get(name, name): payload}


ANSWER_KEYS = ("races", "driverstandings", "constructorstandings", "results", "/drivers/", "/constructors/")
FIXTURE_NAMES = {"/drivers/": "drivers", "/constructors/": "constructors"}


def make_store(db_conn, loader, overrides, now=FIXED_NOW):
    """A store over a transport that sends ASCII JSON, as a server does: a lone surrogate arrives as an escape."""
    answers = {key: (overrides or {}).get(key, loader(FIXTURE_NAMES.get(key, key))) for key in ANSWER_KEYS}

    def handler(request: httpx.Request) -> httpx.Response:
        for key, payload in answers.items():
            if key in request.url.path:
                return httpx.Response(200, content=json.dumps(payload).encode())
        return httpx.Response(404, json={"error": "unexpected path"})

    client = JolpicaClient(transport=wrap_transport(handler))
    return client, SeasonStore(db_conn, client, now=lambda: now)


@pytest.mark.parametrize("getter", NUMBER_FIELDS)
async def test_a_whole_number_over_64_bits_is_a_data_error(db_conn, jolpica_payload, getter):
    overrides = changed(jolpica_payload, NUMBER_FIELDS[getter], OVER_64_BITS)
    client, store = make_store(db_conn, jolpica_payload, overrides)

    with pytest.raises(sqlite3.DataError) as raised:
        await GETTERS[getter](store)

    assert str(raised.value) == ERROR_TEXT
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
    await client.aclose()


@pytest.mark.parametrize("getter", TEXT_FIELDS)
async def test_a_text_that_is_not_valid_unicode_is_a_data_error(db_conn, jolpica_payload, getter):
    overrides = changed(jolpica_payload, TEXT_FIELDS[getter], LONE_SURROGATE)
    client, store = make_store(db_conn, jolpica_payload, overrides)

    with pytest.raises(sqlite3.DataError) as raised:
        await GETTERS[getter](store)

    assert str(raised.value) == ERROR_TEXT
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
    await client.aclose()


async def test_the_cache_keeps_its_old_rows_after_such_an_answer(db_conn, jolpica_payload):
    client, store = make_store(db_conn, jolpica_payload, None)
    await store.get_schedule(SEASON)
    old_rows = select_races(db_conn, SEASON)
    bad = changed(jolpica_payload, NUMBER_FIELDS["schedule"], OVER_64_BITS)
    later = FIXED_NOW + datetime.timedelta(days=400)
    client2, store2 = make_store(db_conn, jolpica_payload, bad, now=later)

    with pytest.raises(sqlite3.DataError):
        await store2.get_schedule(SEASON)

    assert old_rows
    assert select_races(db_conn, SEASON) == old_rows
    await client.aclose()
    await client2.aclose()


async def test_the_largest_64_bit_number_is_stored(db_conn, jolpica_payload):
    overrides = changed(jolpica_payload, NUMBER_FIELDS["drivers"], LARGEST_64_BITS)
    client, store = make_store(db_conn, jolpica_payload, overrides)

    result = await store.get_drivers(SEASON)

    assert result.data[-1].permanent_number == LARGEST_64_BITS
    await client.aclose()


@pytest.mark.parametrize("error", [KeyError("k"), ValueError("v")], ids=["key_error", "value_error"])
def test_another_error_in_a_write_stays_as_it_is(db_conn, monkeypatch, error):
    def fail(cursor, races, season=None):
        raise error

    monkeypatch.setattr(entities, "_upsert_races_cursor", fail)

    with pytest.raises(type(error)) as raised:
        entities.upsert_races(db_conn, [], SEASON)

    assert raised.value is error


async def test_the_app_shows_load_failed_for_such_an_answer(db_conn, jolpica_payload):
    overrides = changed(jolpica_payload, NUMBER_FIELDS["schedule"], OVER_64_BITS)
    client, store = make_store(db_conn, jolpica_payload, overrides)
    app = PitwallApp(config=AppConfig(season=SEASON), store=store)

    async with app.run_test() as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        state = (app.is_running, app.sub_title, app.load_error)

    assert state == (True, "season 2026 · load failed", ERROR_TEXT)
    await client.aclose()
