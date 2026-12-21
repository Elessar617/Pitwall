"""The capture script follows no redirect, and a target that cannot be parsed is a transport error."""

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


class CountingBody(io.BytesIO):
    """A body that counts each read, so a test can show that nobody read it."""

    reads = 0

    def read(self, size: int | None = -1) -> bytes:
        self.reads += 1
        return super().read(size)


def answer(url: str, code: int, location: str | None = None, body: bytes | io.BytesIO = b"") -> addinfourl:
    headers = Message()
    if location is not None:
        headers["Location"] = location
    return Answer(io.BytesIO(body) if isinstance(body, bytes) else body, headers, url, code)


class FakeHttps(urllib.request.HTTPSHandler):
    """Answers each https URL from a table of (code, location, body). An URL not in the table gets 200 and []. It makes no connection.

    `given` keeps each answer alive. An answer that Python deletes closes its body, so without `given` a test could not tell
    if the script closed it.
    """

    def __init__(self, table: dict[str, tuple[int, str | None, bytes | io.BytesIO]]) -> None:
        super().__init__()
        self.table = table
        self.seen: list[str] = []
        self.given: list[addinfourl] = []

    def https_open(self, req):
        self.seen.append(req.full_url)
        code, location, body = self.table.get(req.full_url, (200, None, b"[]"))
        self.given.append(answer(req.full_url, code, location, body))
        return self.given[-1]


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
    # The redirect rule is the one that the script built into its own opener, whatever its class is called.
    handlers = cap.OPENER.handlers  # ty: ignore[unresolved-attribute] - the type stubs do not declare handlers
    rule = next(h for h in handlers if isinstance(h, urllib.request.HTTPRedirectHandler))
    monkeypatch.setattr(cap, "OPENER", urllib.request.build_opener(rule, https, http))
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


REDIRECTS = {
    "same_host": (302, "https://api.openf1.org/v1/laps2"),
    "other_host": (302, "https://other.example.test/v1/laps2"),
    "relative_path": (302, "/v1/laps2"),
    "upper_case_scheme": (302, "HTTPS://api.openf1.org/v1/laps2"),
    "http": (302, "http://api.openf1.org/v1/laps2"),
    "code_301": (301, "https://other.example.test/x"),
    "code_303": (303, "https://other.example.test/x"),
    "code_307": (307, "https://other.example.test/x"),
    "code_308": (308, "https://other.example.test/x"),
}
# passes-by-design: the old rule refused a redirect to http too, so this id gave the same result.
PASSES_BY_DESIGN = {"http"}


@pytest.mark.parametrize("case", REDIRECTS)
def test_no_redirect_is_followed(monkeypatch, case):
    code, location = REDIRECTS[case]
    https, http = install(monkeypatch, {URL: (code, location, b"")})

    status, _headers, body = cap.real_fetch(URL, TIMEOUT_S)

    assert (status, body) == (code, "")
    assert https.seen == [URL]
    assert http.calls == []


def test_the_body_of_a_redirect_is_not_read(monkeypatch):
    body = CountingBody(b"x" * 1000)
    install(monkeypatch, {URL: (302, "https://api.openf1.org/v1/laps2", body)})

    cap.real_fetch(URL, TIMEOUT_S)

    assert body.reads == 0
    assert body.closed


def test_a_redirect_is_a_gap_with_its_status(monkeypatch):
    install(monkeypatch, {URL: (308, "https://api.openf1.org/v1/laps2", b"")})
    client = cap.RateLimitedClient(cap.real_fetch, lambda seconds: None, lambda: 0.0)

    assert cap.fetch_rows(client, URL) == (None, "HTTP 308")


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_the_answer_with_a_redirect_target_that_cannot_be_parsed_is_closed_and_not_read(monkeypatch, code):
    body = CountingBody(b"x" * 1000)
    install(monkeypatch, {URL: (code, "https://[", body)})

    status, _headers, _body = cap.real_fetch(URL, TIMEOUT_S)

    assert status == 0
    assert body.reads == 0
    assert body.closed


@pytest.mark.parametrize("location", ["https://[", "//["])
def test_a_redirect_target_that_cannot_be_parsed_is_status_0(monkeypatch, location):
    https, _http = install(monkeypatch, {URL: (302, location, b"")})
    client = cap.RateLimitedClient(cap.real_fetch, lambda seconds: None, lambda: 0.0)

    assert cap.real_fetch(URL, TIMEOUT_S)[0] == 0
    assert cap.fetch_rows(client, URL) == (None, "transport error")
    # One answer for the call of real_fetch, and one for each attempt of the client.
    assert [given.closed for given in https.given] == [True] * (1 + cap.MAX_ATTEMPTS)
