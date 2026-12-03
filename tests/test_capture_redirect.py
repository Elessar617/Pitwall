"""The capture script follows a redirect to https only, and a target that cannot be parsed is a transport error."""

import io
import urllib.request
from email.message import Message
from urllib.response import addinfourl

import capture_openf1_session as cap
import pytest

URL = "https://api.openf1.org/v1/laps?session_key=11291"
TIMEOUT_S = 5.0


class Answer(addinfourl):
    """An urllib answer. The error processor of the opener reads its msg."""

    msg = "answer"


def answer(url: str, code: int, location: str | None = None, body: bytes = b"") -> addinfourl:
    headers = Message()
    if location is not None:
        headers["Location"] = location
    return Answer(io.BytesIO(body), headers, url, code)


class FakeHttps(urllib.request.HTTPSHandler):
    """Answers each https URL from a table of (code, location, body). It makes no connection."""

    def __init__(self, table: dict[str, tuple[int, str | None, bytes]]) -> None:
        super().__init__()
        self.table = table
        self.seen: list[str] = []

    def https_open(self, req):
        self.seen.append(req.full_url)
        code, location, body = self.table[req.full_url]
        return answer(req.full_url, code, location, body)


class FakeHttp(urllib.request.HTTPHandler):
    """Records each http call. A call means that the script followed a redirect to http."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str] = []

    def http_open(self, req):
        self.calls.append(req.full_url)
        return answer(req.full_url, 200, None, b"[]")


def install(monkeypatch, table):
    https, http = FakeHttps(table), FakeHttp()
    monkeypatch.setattr(cap, "OPENER", urllib.request.build_opener(cap.HttpsOnlyRedirects, https, http))
    return https, http


def test_a_redirect_to_a_url_that_is_not_https_is_refused_and_not_followed(monkeypatch):
    _https, http = install(monkeypatch, {URL: (302, "http://evil.example.test/x", b"")})

    status, _headers, _body = cap.real_fetch(URL, TIMEOUT_S)

    assert status == 302
    assert http.calls == []


def test_a_redirect_to_http_is_a_gap_with_the_http_302_cause(monkeypatch):
    install(monkeypatch, {URL: (302, "http://evil.example.test/x", b"")})
    client = cap.RateLimitedClient(cap.real_fetch, lambda seconds: None, lambda: 0.0)

    assert cap.fetch_rows(client, URL) == (None, "HTTP 302")


def test_a_redirect_to_https_is_still_followed(monkeypatch):
    target = "https://api.openf1.org/v1/laps2"
    install(monkeypatch, {URL: (302, target, b""), target: (200, None, b'[{"lap": 1}]')})

    assert cap.real_fetch(URL, TIMEOUT_S) == (200, {}, '[{"lap": 1}]')


def test_a_relative_redirect_stays_https(monkeypatch):
    target = "https://api.openf1.org/v1/laps3"
    https, http = install(monkeypatch, {URL: (302, "/v1/laps3", b""), target: (200, None, b"[]")})

    assert cap.real_fetch(URL, TIMEOUT_S)[0] == 200
    assert https.seen == [URL, target]
    assert http.calls == []


@pytest.mark.parametrize("location", ["https://[", "//["])
def test_a_redirect_target_that_cannot_be_parsed_is_status_0(monkeypatch, location):
    install(monkeypatch, {URL: (302, location, b"")})
    client = cap.RateLimitedClient(cap.real_fetch, lambda seconds: None, lambda: 0.0)

    assert cap.real_fetch(URL, TIMEOUT_S)[0] == 0
    assert cap.fetch_rows(client, URL) == (None, "transport error")
