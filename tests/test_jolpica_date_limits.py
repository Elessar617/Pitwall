"""A Jolpica date at the edge of the calendar gives a typed error, and the app stays alive."""

import copy
import datetime

import httpx
import pytest
from conftest import _season_payloads

from pitwall.api.jolpica import JolpicaClient
from pitwall.app import PitwallApp
from pitwall.cache.store import SeasonStore
from pitwall.config import AppConfig
from pitwall.errors import DataParseError

# Each pair is a local date and time that has no UTC equivalent inside the years 1 to 9999.
OVERFLOW_PAIRS = {
    "last_day_west_offset": ("9999-12-31", "23:00:00-05:00"),
    "first_day_east_offset": ("0001-01-01", "00:00:00+05:00"),
}
PLACES = ["race", "session"]
MAX_TEXT_CHARS = 300


def races_body(jolpica_payload, date: str, time: str, place: str) -> dict:
    """Return the schedule answer with the pair in the race date or in the first practice block."""
    body = copy.deepcopy(_season_payloads(jolpica_payload)["races"])
    race = body["MRData"]["RaceTable"]["Races"][0]
    if place == "race":
        race["date"], race["time"] = date, time
    else:
        race["FirstPractice"] = {"date": date, "time": time}
    return body


def serving(body: dict) -> httpx.MockTransport:
    return httpx.MockTransport(lambda request: httpx.Response(200, json=body))


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("pair", OVERFLOW_PAIRS)
async def test_a_date_that_cannot_become_utc_is_a_data_parse_error(jolpica_payload, pair, place):
    date, time = OVERFLOW_PAIRS[pair]
    body = races_body(jolpica_payload, date, time, place)

    async with JolpicaClient(transport=serving(body)) as client:
        with pytest.raises(DataParseError) as raised:
            await client.get_races(2026)

    assert len(str(raised.value)) <= MAX_TEXT_CHARS


# passes-by-design: the two edges read fine when the offset is zero.
@pytest.mark.parametrize(
    ("date", "time", "expected"),
    [
        ("0001-01-01", "00:00:00Z", datetime.datetime(1, 1, 1, tzinfo=datetime.UTC)),
        ("9999-12-31", "23:59:59Z", datetime.datetime(9999, 12, 31, 23, 59, 59, tzinfo=datetime.UTC)),
    ],
    ids=["first_utc_date", "last_utc_date"],
)
async def test_the_first_and_last_utc_dates_are_read(jolpica_payload, date, time, expected):
    body = races_body(jolpica_payload, date, time, "race")

    async with JolpicaClient(transport=serving(body)) as client:
        races = await client.get_races(2026)

    assert races[0].start == expected


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("pair", OVERFLOW_PAIRS)
async def test_the_app_shows_load_failed_for_such_a_date(db_conn, jolpica_payload, pair, place):
    date, time = OVERFLOW_PAIRS[pair]
    client = JolpicaClient(transport=serving(races_body(jolpica_payload, date, time, place)))
    app = PitwallApp(config=AppConfig(season=2026), store=SeasonStore(db_conn, client))

    async with app.run_test() as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        state = (app.is_running, app.sub_title)

    assert state == (True, "season 2026 · load failed")
    await client.aclose()
