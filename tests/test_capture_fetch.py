"""Behavior tests for the real HTTP function of the capture script and for answers it must not trust.

The tests replace urlopen with a fake. They never touch the network and never wait.
"""

import http.client
import io
import urllib.error
from email.message import Message
from typing import Any

import capture_openf1_session as cap
import pytest
from test_capture_network import START, FakeWorld, ok, read_manifest, reply, run

URL = "https://api.openf1.org/v1/laps?session_key=11291"
TIMEOUT_S = 5.0


class FakeAnswer:
    """What urlopen gives back: a context manager with a status, headers, and read()."""

    def __init__(self, body: bytes | Exception, status: int = 200) -> None:
        self.status = status
        self.headers = Message()
        self._body = body
        self.amounts: list[int] = []

    def __enter__(self) -> "FakeAnswer":
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self, amount: int = -1) -> bytes:
        self.amounts.append(amount)
        if isinstance(self._body, Exception):
            raise self._body
        return self._body if amount < 0 else self._body[:amount]


def patch_urlopen(monkeypatch: pytest.MonkeyPatch, outcome: Any) -> None:
    def fake_urlopen(request: Any, timeout: float) -> Any:
        assert request.full_url == URL
        assert timeout == TIMEOUT_S
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(cap.OPENER, "open", fake_urlopen)


def http_error(status: int, **headers: str) -> urllib.error.HTTPError:
    message = Message()
    for name, value in headers.items():
        message[name.replace("_", "-")] = value
    return urllib.error.HTTPError(URL, status, "refused", message, io.BytesIO(b"error body"))


# --- the real HTTP function ---------------------------------------------------------------


def test_real_fetch_returns_the_status_and_the_text_of_a_good_answer(monkeypatch):
    patch_urlopen(monkeypatch, FakeAnswer(b'[{"lap": 1}]'))

    assert cap.real_fetch(URL, TIMEOUT_S) == (200, {}, '[{"lap": 1}]')


def test_real_fetch_returns_the_status_of_a_404_answer_and_does_not_raise(monkeypatch):
    patch_urlopen(monkeypatch, http_error(404))

    status, _headers, _body = cap.real_fetch(URL, TIMEOUT_S)

    assert status == 404


def test_real_fetch_returns_the_retry_after_header_of_a_429_answer(monkeypatch):
    patch_urlopen(monkeypatch, http_error(429, Retry_After="7"))

    status, headers, _body = cap.real_fetch(URL, TIMEOUT_S)

    assert status == 429
    assert cap.retry_wait(status, headers, 0) == 7.0


@pytest.mark.parametrize(
    "failure",
    [urllib.error.URLError("no route"), TimeoutError("slow"), http.client.RemoteDisconnected("gone")],
    ids=["url-error", "timeout", "disconnected"],
)
def test_real_fetch_reads_a_failed_connection_as_a_transport_error(monkeypatch, failure):
    patch_urlopen(monkeypatch, failure)

    assert cap.real_fetch(URL, TIMEOUT_S)[0] == 0


def test_real_fetch_reads_a_body_cut_short_as_a_transport_error(monkeypatch):
    patch_urlopen(monkeypatch, FakeAnswer(http.client.IncompleteRead(b"par")))

    assert cap.real_fetch(URL, TIMEOUT_S)[0] == 0


def test_real_fetch_reads_a_body_that_is_not_utf8_as_a_transport_error(monkeypatch):
    patch_urlopen(monkeypatch, FakeAnswer(b"\xff\xfe"))

    assert cap.real_fetch(URL, TIMEOUT_S)[0] == 0


@pytest.mark.parametrize("url", ["http://api.openf1.org/v1/laps", "file:///etc/hosts"])
def test_real_fetch_refuses_a_url_that_is_not_https(url):
    with pytest.raises(ValueError, match="non-https"):
        cap.real_fetch(url, TIMEOUT_S)


# --- the read limit ------------------------------------------------------------------------


def test_real_fetch_reads_at_most_the_limit_plus_one_byte(monkeypatch):
    answer = FakeAnswer(b"[]")
    patch_urlopen(monkeypatch, answer)

    cap.real_fetch(URL, TIMEOUT_S)

    assert answer.amounts == [cap.MAX_BODY_BYTES + 1]


def test_real_fetch_returns_a_body_of_exactly_the_limit(monkeypatch):
    patch_urlopen(monkeypatch, FakeAnswer(b" " * cap.MAX_BODY_BYTES))

    status, _headers, body = cap.real_fetch(URL, TIMEOUT_S)

    assert (status, len(body)) == (200, cap.MAX_BODY_BYTES)


def test_real_fetch_returns_the_too_large_status_for_one_byte_over_the_limit(monkeypatch):
    patch_urlopen(monkeypatch, FakeAnswer(b" " * (cap.MAX_BODY_BYTES + 1)))

    assert cap.real_fetch(URL, TIMEOUT_S) == (cap.STATUS_TOO_LARGE, {}, "")


def test_a_body_over_the_limit_is_a_gap_and_is_not_retried(tmp_path):
    world = FakeWorld(lambda url, _i: reply(cap.STATUS_TOO_LARGE) if "/laps?" in url else None)

    assert run(world, tmp_path) == cap.EXIT_INCOMPLETE
    assert read_manifest(tmp_path)["gaps"] == [{"kind": "stream", "name": "laps", "cause": "body too large"}]
    assert len(world.urls_for("/laps?")) == 1


# --- answers that look complete but are not -------------------------------------------------


def test_a_session_without_drivers_is_a_gap_and_not_a_complete_capture(tmp_path):
    world = FakeWorld(lambda url, _i: reply(404) if "/drivers?" in url else None)

    assert run(world, tmp_path) == cap.EXIT_INCOMPLETE
    manifest = read_manifest(tmp_path)
    assert manifest["complete"] is False
    assert manifest["gaps"] == [{"kind": "stream", "name": "drivers", "cause": "no drivers"}]


def test_a_failed_drivers_stream_gives_one_gap_and_not_two(tmp_path):
    world = FakeWorld(lambda url, _i: reply(500) if "/drivers?" in url else None)

    assert run(world, tmp_path) == cap.EXIT_INCOMPLETE
    assert read_manifest(tmp_path)["gaps"] == [{"kind": "stream", "name": "drivers", "cause": "HTTP 500"}]


def test_rows_that_are_not_objects_are_a_gap(tmp_path):
    world = FakeWorld(lambda url, _i: ok(["text", 7]) if "/laps?" in url else None)

    assert run(world, tmp_path) == cap.EXIT_INCOMPLETE
    gaps = read_manifest(tmp_path)["gaps"]
    assert gaps == [{"kind": "stream", "name": "laps", "cause": "JSON is not a list of objects"}]
    assert not (tmp_path / "1285_11291" / "laps.json").exists()


# 200000 levels is far past the recursion limit of CPython. The lone surrogate is the nearest
# body that fetch_rows can receive: real_fetch maps bytes that are not UTF-8 to status 0.
UNREADABLE_BODIES = {"deep": "[" * 200000, "lone_surrogate": "\udcff["}


def client_answering(body: str) -> cap.RateLimitedClient:
    """A real client over a fake fetch that answers every request with 200 and `body`."""
    return cap.RateLimitedClient(lambda url, timeout: (200, {}, body), lambda seconds: None, lambda: 0.0)


@pytest.mark.parametrize("body", list(UNREADABLE_BODIES.values()), ids=list(UNREADABLE_BODIES))
def test_a_body_that_is_not_readable_json_is_a_gap_with_the_non_json_cause(tmp_path, body):
    world = FakeWorld(lambda url, _i: reply(200, body=body) if "/laps?" in url else None)

    assert cap.fetch_rows(client_answering(body), URL) == (None, "non-JSON body")
    assert run(world, tmp_path) == cap.EXIT_INCOMPLETE
    gaps = read_manifest(tmp_path)["gaps"]
    assert gaps == [{"kind": "stream", "name": "laps", "cause": "non-JSON body"}]


def test_a_driver_row_without_a_whole_number_is_skipped(tmp_path):
    rows = [{"driver_number": 1}, {"driver_number": "x"}, {"driver_number": None}, {"name": "no number"}]
    world = FakeWorld(lambda url, _i: ok(rows) if "/drivers?" in url else None)

    assert run(world, tmp_path) == cap.EXIT_OK
    assert read_manifest(tmp_path)["driver_count"] == 1
    assert all("driver_number=1&" in url for url in world.urls_for("/location?"))


def test_location_rows_with_odd_field_types_still_sort(tmp_path):
    odd = [{"date": None, "driver_number": "x"}, {"date": START, "driver_number": 1}, {"driver_number": 1}]
    world = FakeWorld(lambda url, _i: ok(odd) if "/location?" in url else None)

    assert run(world, tmp_path) == cap.EXIT_OK
    assert read_manifest(tmp_path)["location_records"] == 6
