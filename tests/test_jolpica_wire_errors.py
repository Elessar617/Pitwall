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


async def test_a_good_answer_stays_good_when_a_header_holds_a_byte_outside_ascii():
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=PLAIN, headers=[(b"x-note", b"caf\xe9")])

    async with JolpicaClient(transport=wrap_transport(answer)) as client:
        assert await client.get_races(2026) == []


async def test_a_cookie_outside_ascii_does_not_harm_the_next_request():
    sent = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request.headers.get("cookie"))
        return httpx.Response(200, content=PLAIN, headers=[(b"set-cookie", b"a=\xe9; Path=/")])

    async with JolpicaClient(transport=wrap_transport(answer)) as client:
        assert [await client.get_races(2026), await client.get_races(2026)] == [[], []]

    assert sent == [None, None]


def redirecting(location: bytes):
    return wrap_transport(lambda request: httpx.Response(301, headers=[(b"location", location)]))


# httpx builds the next request of a redirect, also when it does not follow it. It raises these errors for a target
# that it cannot use, and none of them is an httpx.RequestError. The second value is the class name of that error.
UNUSABLE_TARGETS = {
    "host_with_a_bad_a_label": (b"https://xn--zz--zz.example/", "IDNAError"),
    "no_host_and_no_slash": (b"mailto:a", "InvalidURL"),
    "address_with_two_closing_brackets": (b"//[::1%]]", "ValueError"),
}


@pytest.mark.parametrize("case", UNUSABLE_TARGETS)
async def test_a_redirect_target_that_httpx_cannot_use_is_a_network_error(case):
    location, first_error = UNUSABLE_TARGETS[case]

    async with JolpicaClient(transport=redirecting(location)) as client:
        with pytest.raises(JolpicaNetworkError, match="Transport error communicating with Jolpica API") as raised:
            await client.get_races(2026)

    assert type(raised.value.__cause__).__name__ == first_error


async def test_a_redirect_target_outside_ascii_keeps_its_status():
    async with JolpicaClient(transport=redirecting(b"/caf\xe9")) as client:
        with pytest.raises(JolpicaHttpError, match="301"):
            await client.get_races(2026)


APP_CASES = {
    "undecodable": serving(PLAIN, **{"content-encoding": "gzip"}),
    "infinite_total": serving(total_body("Infinity")),
    "redirect_outside_ascii": redirecting(b"/caf\xe9"),
    "redirect_with_a_bad_a_label": redirecting(b"https://xn--zz--zz.example/"),
    "redirect_with_no_host": redirecting(b"mailto:a"),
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
