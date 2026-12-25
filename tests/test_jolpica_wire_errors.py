"""A Jolpica answer that cannot be read gives a typed error, and the app stays alive."""

import gzip
import json

import httpx
import pytest
from conftest import wrap_transport

from pitwall.api.jolpica import JolpicaClient
from pitwall.app import PitwallApp
from pitwall.cache.store import SeasonStore
from pitwall.config import AppConfig
from pitwall.errors import DataParseError, JolpicaHttpError, JolpicaNetworkError

PLAIN = json.dumps({"MRData": {"total": "0", "RaceTable": {"Races": []}}}).encode()
GOOD_GZIP = gzip.compress(PLAIN)
# The last four bytes of a gzip stream hold the size, and the four before them hold the check value.
BAD_CHECK_GZIP = GOOD_GZIP[:-8] + b"\x00\x00\x00\x00" + GOOD_GZIP[-4:]
UNDECODABLE = {
    "gzip_header_plain_body": ("gzip", PLAIN),
    "gzip_wrong_check_value": ("gzip", BAD_CHECK_GZIP),
    "deflate_header_plain_body": ("deflate", PLAIN),
    "gzip_deflate_header_plain_body": ("gzip, deflate", PLAIN),
}
TOTALS = ["Infinity", "-Infinity", "1e400"]


def serving(body: bytes, **headers: str):
    return wrap_transport(lambda request: httpx.Response(200, content=body, headers=headers))


def total_body(raw_total: str) -> bytes:
    return ('{"MRData": {"total": ' + raw_total + ', "RaceTable": {"Races": []}}}').encode()


@pytest.mark.parametrize("case", UNDECODABLE)
async def test_a_body_that_cannot_be_decoded_is_a_network_error(case):
    coding, body = UNDECODABLE[case]

    async with JolpicaClient(transport=serving(body, **{"content-encoding": coding})) as client:
        with pytest.raises(JolpicaNetworkError, match="Transport error communicating with Jolpica API"):
            await client.get_races(2026)


@pytest.mark.parametrize("raw_total", TOTALS)
async def test_an_infinite_total_is_a_data_error(raw_total):
    async with JolpicaClient(transport=serving(total_body(raw_total))) as client:
        with pytest.raises(DataParseError, match="Malformed or missing total in MRData envelope"):
            await client.get_races(2026)


@pytest.mark.parametrize("target", ["https://example.com/races.json", "http://api.jolpi.ca/ergast/f1/2026.json"])
async def test_a_redirect_is_an_error_after_one_request(target):
    # SECURITY.md names the hosts of the app and says that it uses HTTPS. A redirect could name another host or HTTP.
    asked = []

    def redirect(request: httpx.Request) -> httpx.Response:
        asked.append((request.url.scheme, request.url.host))
        return httpx.Response(301, headers={"location": target})

    async with JolpicaClient(transport=wrap_transport(redirect)) as client:
        with pytest.raises(JolpicaHttpError, match="301"):
            await client.get_races(2026)

    assert asked == [("https", "api.jolpi.ca")]


APP_CASES = {
    "undecodable": serving(PLAIN, **{"content-encoding": "gzip"}),
    "infinite_total": serving(total_body("Infinity")),
}


@pytest.mark.parametrize("case", APP_CASES)
async def test_the_app_shows_load_failed_for_such_an_answer(db_conn, case):
    client = JolpicaClient(transport=APP_CASES[case])
    app = PitwallApp(config=AppConfig(season=2026), store=SeasonStore(db_conn, client))

    async with app.run_test() as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        state = (app.is_running, app.sub_title)

    assert state == (True, "season 2026 · load failed")
    await client.aclose()
