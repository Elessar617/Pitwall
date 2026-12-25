"""The feed client through updates(): negotiate, stream open, refusals, handshake, subscribe and events."""

import asyncio
import math
import time
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from deep_json import OPEN_LIST
from f1feed_fakes import Collector, Conn, Harness, Raise, WaitFor, change_record, good_script, snapshot_record, sse

from pitwall.f1feed.client import DEFAULT_TOPICS, FeedClient, FeedPolicy
from pitwall.f1feed.errors import (
    FeedDroppedError,
    FeedError,
    FeedProtocolError,
    FeedRefusedError,
    FeedTooLargeError,
)
from pitwall.f1feed.limits import MAX_ANSWER_BYTES, MAX_LINE_BYTES

BASE = "https://livetiming.formula1.com/signalrcore"


@pytest.fixture
async def harness():
    async with Harness() as built:
        yield built


async def test_negotiate_posts_the_signalrcore_url_and_reads_the_token(harness):
    fake, client = harness.build(Conn(conn_id="ab/c+1"))
    collector = Collector(client.updates())

    await fake.wait_reached("stream")
    await collector.stop()

    negotiate, opened = fake.requests[0], fake.requests[1]
    assert negotiate.method == "POST"
    assert str(negotiate.url) == f"{BASE}/negotiate?negotiateVersion=1"
    assert opened.method == "GET"
    assert str(opened.url.copy_with(query=None)) == BASE
    assert opened.url.params["id"] == "ab/c+1"
    assert opened.headers["accept"] == "text/event-stream"
    assert opened.headers["accept-encoding"] == "identity"


# A client of the caller with a login header, a default auth, a Cookie header and a cookie in its jar.
HOSTILE_CLIENT = {
    "headers": {"Authorization": "Bearer caller-token", "Cookie": "header_cookie=1"},
    "auth": ("user", "password"),
    "cookies": {"jar_cookie": "2"},
}


@pytest.mark.parametrize("http_options", [{}, HOSTILE_CLIENT], ids=["plain client", "client with a login and cookies"])
async def test_no_request_carries_a_login_header_or_uses_a_banned_path(harness, http_options):
    fake, client = harness.build(Conn(), http_options=http_options)
    collector = Collector(client.updates())

    await fake.wait_reached("stream")
    await harness.sleep.arrived(10.0)
    await collector.stop()

    assert len(fake.requests) >= 4
    for request in fake.requests:
        assert "authorization" not in request.headers
        assert "cookie" not in request.headers
        assert not request.url.path.startswith("/signalr/")
        assert "/static/" not in request.url.path
        assert request.url.host == "livetiming.formula1.com"


def cookie_pairs(request):
    """Return the cookies of a request as a dict, or None when it has no Cookie header."""
    header = request.headers.get("cookie")
    return None if header is None else dict(part.split("=", 1) for part in header.split("; "))


def feed_cookies(number, extra=()):
    """The two cookies of the live feed (an AWS load balancer), with a value that names the connection.

    A cookie lives for a relative time (Max-Age). An absolute date would make the test depend on the wall clock.
    """
    return [
        ("set-cookie", f"AWSALB=a{number}; Max-Age=3600; Path=/"),
        ("set-cookie", f"AWSALBCORS=c{number}; Max-Age=3600; Path=/; SameSite=None; Secure"),
        *extra,
    ]


# Wall clock offsets in seconds: now, and 10 years ahead. A cookie with a fixed date fails under the second.
@pytest.mark.parametrize("clock_offset_s", [0, 10 * 365 * 86_400])
async def test_feed_cookies_come_back_within_one_connection_only(harness, monkeypatch, clock_offset_s):
    real_time = time.time
    monkeypatch.setattr(time, "time", lambda: real_time() + clock_offset_s)
    gate = asyncio.Event()
    stream_cookie = [("set-cookie", "STREAMID=s1; Path=/")]
    first = Conn(
        script=good_script(WaitFor(gate)),
        negotiate_headers=feed_cookies(1),
        stream_headers=stream_cookie,
    )
    second = Conn(negotiate_headers=feed_cookies(2))
    fake, client = harness.build(first, second, http_options={"cookies": {"jar_cookie": "preset"}})
    collector = Collector(client.updates())

    await collector.next()
    (await harness.sleep.arrived(10.0)).release()
    await fake.wait_reached("post2")
    gate.set()
    (await harness.sleep.arrived(2.0)).release()
    again = await collector.next()
    await fake.wait_reached("stream")
    await collector.stop()

    requests = fake.requests
    negotiates = [i for i, request in enumerate(requests) if request.url.path.endswith("/negotiate")]
    assert len(negotiates) == 2
    first_connection, second_connection = requests[negotiates[0] : negotiates[1]], requests[negotiates[1] :]
    both_first = {"AWSALB": "a1", "AWSALBCORS": "c1"}
    # Each negotiate starts with no cookie, and no request carries the cookie of the caller's jar.
    assert cookie_pairs(first_connection[0]) is None
    assert cookie_pairs(second_connection[0]) is None
    # The stream open and each POST of connection 1 send back the two cookies of its negotiate answer, and no other.
    assert [request.method for request in first_connection] == ["POST", "GET", "POST", "POST", "POST"]
    assert cookie_pairs(first_connection[1]) == both_first
    assert [cookie_pairs(request) for request in first_connection[2:]] == [{**both_first, "STREAMID": "s1"}] * 3
    # A reconnect gets the cookies of its own negotiate answer only.
    assert again.connection == 2
    assert cookie_pairs(second_connection[1]) == {"AWSALB": "a2", "AWSALBCORS": "c2"}
    assert all("c1" not in str(request.headers) for request in second_connection)


@pytest.mark.parametrize(("where", "requests_sent"), [("negotiate", 1), ("stream", 2), ("post", 3)])
async def test_redirect_is_refused_after_one_request(harness, where, requests_sent):
    to_another_host = {"location": "http://other.example/signalr/negotiate"}
    conn = {
        "negotiate": Conn(negotiate_status=302, negotiate_headers=to_another_host),
        "stream": Conn(stream_status=302, stream_headers=to_another_host),
        "post": Conn(post_statuses=[302], post_headers=to_another_host),
    }[where]
    fake, client = harness.build(conn, Conn(), http_options={"follow_redirects": True})
    collector = Collector(client.updates())

    with pytest.raises(FeedRefusedError) as caught:
        await collector.next()
    await collector.task

    assert caught.value.status == 302
    assert len(fake.requests) == requests_sent
    assert fake.negotiates == 1
    assert {request.url.host for request in fake.requests} == {"livetiming.formula1.com"}
    assert all(stream.closed for stream in fake.streams)


# httpx cannot build a request for these redirect targets, and its error for them is no httpx.TransportError.
UNUSABLE_TARGETS = ["https://xn--zz--zz.example/", "mailto:a", "//[::1%]]"]


@pytest.mark.parametrize("target", UNUSABLE_TARGETS)
@pytest.mark.parametrize("where", ["negotiate", "stream", "post"])
async def test_a_redirect_target_that_httpx_cannot_use_is_a_lost_connection(harness, where, target):
    location = {"location": target}
    bad = {
        "negotiate": Conn(negotiate_status=302, negotiate_headers=location),
        "stream": Conn(stream_status=302, stream_headers=location),
        "post": Conn(post_statuses=[302], post_headers=location),
    }[where]
    fake, client = harness.build(bad, Conn())
    collector = Collector(client.updates())

    (await harness.sleep.arrived(2.0)).release()
    event = await collector.next()
    await collector.stop()

    assert event.kind == "snapshot"
    assert fake.negotiates == 2
    assert all(stream.closed for stream in fake.streams)


async def test_a_cookie_outside_ascii_ends_updates_with_a_feed_error(harness):
    # The HTTP client of the harness keeps cookies, so no later request can be built with it.
    bad = Conn(negotiate_headers=[(b"set-cookie", b"AWSALB=\xe9; Path=/")])
    fake, client = harness.build(bad, Conn(), max_attempts=2)
    collector = Collector(client.updates())

    (await harness.sleep.arrived(2.0)).release()
    with pytest.raises(FeedDroppedError):
        await collector.next()

    assert len(fake.requests) == 1


def test_the_client_docstring_tells_the_caller_to_give_it_an_http_client_of_its_own():
    doc = FeedClient.__doc__ or ""

    assert "AsyncClient" in doc
    assert "of its own" in doc
    assert "shared with no other source" in doc


@pytest.mark.parametrize("status", [401, 403, 404])
async def test_negotiate_refusal_raises_refused_error_with_status(harness, status):
    fake, client = harness.build(Conn(negotiate_status=status))
    collector = Collector(client.updates())

    with pytest.raises(FeedRefusedError) as caught:
        await collector.next()

    assert caught.value.status == status
    assert ("restricted" in str(caught.value)) == (status in {401, 403})
    assert fake.negotiates == 1


async def test_refusal_is_not_retried(harness):
    fake, client = harness.build(Conn(negotiate_status=403), Conn())
    collector = Collector(client.updates())

    with pytest.raises(FeedRefusedError):
        await collector.next()
    await collector.task

    assert fake.negotiates == 1
    assert harness.sleep.delays == []


async def test_stream_open_refusal_raises_refused_error(harness):
    fake, client = harness.build(Conn(stream_status=403), Conn())
    collector = Collector(client.updates())

    with pytest.raises(FeedRefusedError) as caught:
        await collector.next()
    await collector.task

    assert caught.value.status == 403
    assert fake.negotiates == 1
    assert all(stream.closed for stream in fake.streams)
    assert fake.posted == []


@pytest.mark.parametrize(
    "body", [b'{"negotiateVersion":1}', b'{"connectionToken":""}', b'{"connectionToken":7}', b"not json", b"[]"]
)
async def test_negotiate_answer_without_token_raises_protocol_error(harness, body):
    _, client = harness.build(Conn(negotiate_body=body))
    collector = Collector(client.updates())

    with pytest.raises(FeedProtocolError):
        await collector.next()


async def test_negotiate_answer_that_is_not_utf8_raises_protocol_error(harness):
    _, client = harness.build(Conn(negotiate_body=b'{"connectionToken":"\xff"}'))
    collector = Collector(client.updates())

    with pytest.raises(FeedProtocolError):
        await collector.next()


async def test_answer_over_the_cap_raises_too_large(harness):
    _, client = harness.build(Conn(negotiate_body=b" " * (MAX_ANSWER_BYTES + 1)))
    collector = Collector(client.updates())

    with pytest.raises(FeedTooLargeError):
        await collector.next()


@pytest.mark.parametrize("encoding", ["br", "gzip, gzip", "zstd"])
async def test_unbounded_content_encoding_raises_protocol_error(harness, encoding):
    fake, client = harness.build(Conn(negotiate_headers={"content-encoding": encoding}))
    with pytest.raises(FeedProtocolError):
        await Collector(client.updates()).next()

    fake, client = harness.build(Conn(stream_headers={"content-encoding": encoding}))
    with pytest.raises(FeedProtocolError):
        await Collector(client.updates()).next()
    assert all(stream.closed for stream in fake.streams)


@pytest.mark.parametrize(
    "encoding", ["gzip", "deflate", "GZIP", "br", "zstd", "gzip, gzip", "identity, gzip", "x-unknown"]
)
async def test_stream_with_a_content_encoding_raises_protocol_error(harness, encoding):
    fake, client = harness.build(Conn(stream_headers={"content-encoding": encoding}), Conn())
    collector = Collector(client.updates())

    with pytest.raises(FeedProtocolError):
        await collector.next()
    await collector.task

    assert fake.negotiates == 1
    assert fake.posted == []
    assert all(stream.closed for stream in fake.streams)
    assert harness.sleep.delays == []


@pytest.mark.parametrize("encoding", ["identity", "Identity", "identity, identity"])
async def test_stream_with_the_identity_content_encoding_is_read(harness, encoding):
    _, client = harness.build(Conn(stream_headers={"content-encoding": encoding}))
    collector = Collector(client.updates())

    event = await collector.next()
    await collector.stop()

    assert event.kind == "snapshot"


HANDSHAKE_BODY = b'{"protocol":"json","version":1}\x1e'


# A literal body, so a wrong topic name in DEFAULT_TOPICS cannot change both sides of the comparison.
SUBSCRIBE_BODY = (
    b'{"type":1,"invocationId":"0","target":"Subscribe","arguments":[["Heartbeat","ExtrapolatedClock","TopThree",'
    b'"TimingStats","TimingAppData","WeatherData","TrackStatus","DriverList","RaceControlMessages","SessionInfo",'
    b'"SessionData","LapCount","TimingData","TeamRadio","PitLaneTimeCollection"]]}\x1e'
)


async def test_handshake_then_subscribe_bodies_are_exact_and_in_order(harness):
    fake, client = harness.build(Conn(conn_id="tok/1"))
    collector = Collector(client.updates())

    await collector.next()
    await collector.stop()

    assert fake.posted == [HANDSHAKE_BODY, SUBSCRIBE_BODY]
    posts = [
        request for request in fake.requests if request.method == "POST" and not request.url.path.endswith("negotiate")
    ]
    assert [request.url.params["id"] for request in posts] == ["tok/1", "tok/1"]
    assert all(request.headers["content-type"] == "text/plain;charset=UTF-8" for request in posts)
    assert fake.requests.index(posts[0]) > [r.method for r in fake.requests].index("GET")


async def test_default_topics_are_the_15_free_topics():
    assert DEFAULT_TOPICS == (
        "Heartbeat",
        "ExtrapolatedClock",
        "TopThree",
        "TimingStats",
        "TimingAppData",
        "WeatherData",
        "TrackStatus",
        "DriverList",
        "RaceControlMessages",
        "SessionInfo",
        "SessionData",
        "LapCount",
        "TimingData",
        "TeamRadio",
        "PitLaneTimeCollection",
    )
    assert len(DEFAULT_TOPICS) == 15
    assert len(set(DEFAULT_TOPICS)) == 15
    assert "LapCount" in DEFAULT_TOPICS
    assert not {"CarData.z", "Position.z", "ChampionshipPrediction"} & set(DEFAULT_TOPICS)
    assert {"Heartbeat", "TimingData", "DriverList", "PitLaneTimeCollection", "RaceControlMessages"} <= set(
        DEFAULT_TOPICS
    )


@pytest.mark.parametrize("statuses", [[401], [202, 403], [404]])
async def test_post_refusal_raises_refused_error(harness, statuses):
    fake, client = harness.build(Conn(post_statuses=statuses), Conn())
    collector = Collector(client.updates())

    with pytest.raises(FeedRefusedError) as caught:
        await collector.next()
    await collector.task

    assert caught.value.status == statuses[-1]
    assert fake.negotiates == 1
    assert all(stream.closed for stream in fake.streams)


async def test_updates_yield_a_snapshot_then_change_events_with_merged_state(harness):
    script = good_script(
        sse(change_record("TimingData", {"Lines": {"1": {"Position": "2"}}}, "2026-12-04T13:45:05.11Z")),
        sse(
            change_record("TimingData", {"Lines": {"1": {"Gap": "+1"}}}, "2026-12-04T13:45:06.5Z"),
            change_record("LapCount", {"CurrentLap": 2}, "2026-12-04T13:45:07Z"),
        ),
        WaitFor(asyncio.Event()),
    )
    _, client = harness.build(Conn(script=script))
    collector = Collector(client.updates())

    snapshot, first, second, third = [await collector.next() for _ in range(4)]
    await collector.stop()

    assert (snapshot.kind, snapshot.connection, snapshot.topic, snapshot.timestamp) == ("snapshot", 1, None, None)
    assert snapshot.state.topics["TimingData"] == {"Lines": {}}
    assert snapshot.change == snapshot_record()["result"]
    assert (first.kind, first.topic, first.change) == ("change", "TimingData", {"Lines": {"1": {"Position": "2"}}})
    assert first.timestamp == datetime(2026, 12, 4, 13, 45, 5, 110000, tzinfo=UTC)
    assert first.state.topics["TimingData"] == {"Lines": {"1": {"Position": "2"}}}
    assert second.state.topics["TimingData"] == {"Lines": {"1": {"Position": "2", "Gap": "+1"}}}
    assert second.timestamp == datetime(2026, 12, 4, 13, 45, 6, 500000, tzinfo=UTC)
    assert third.topic == "LapCount"
    assert third.state.topics["LapCount"] == {"CurrentLap": 2}
    assert snapshot.state.topics["TimingData"] == {"Lines": {}}
    assert first.connection == second.connection == third.connection == 1


async def test_changing_a_yielded_change_does_not_change_the_state_of_any_event(harness):
    script = good_script(
        sse(change_record("TimingData", {"Lines": {"1": {"Sectors": [1]}}})),
        sse(change_record("LapCount", {"CurrentLap": 2})),
        WaitFor(asyncio.Event()),
    )
    _, client = harness.build(Conn(script=script))
    collector = Collector(client.updates())

    snapshot, first, last = [await collector.next() for _ in range(3)]
    await collector.stop()
    snapshot.change["TimingData"]["Lines"]["9"] = {"added": True}
    first.change["Lines"]["1"]["Sectors"].append(99)

    assert snapshot.state.topics["TimingData"] == {"Lines": {}}
    assert first.state.topics["TimingData"] == {"Lines": {"1": {"Sectors": [1]}}}
    assert last.state.topics["TimingData"] == {"Lines": {"1": {"Sectors": [1]}}}


@pytest.mark.parametrize(
    ("stamp", "microsecond"),
    [
        ("2026-12-04T13:45:05Z", 0),
        ("2026-12-04T13:45:05.1Z", 100000),
        ("2026-12-04T13:45:05.11Z", 110000),
        ("2026-12-04T13:45:05.111Z", 111000),
        ("2026-12-04T13:45:05.11111Z", 111110),
        ("2026-12-04T13:45:05.1111111Z", 111111),
        ("2026-12-04T13:45:05.123+00:00", 123000),
    ],
)
async def test_timestamps_with_every_fraction_form_parse(harness, stamp, microsecond):
    script = good_script(sse(change_record("LapCount", {"CurrentLap": 1}, stamp)), WaitFor(asyncio.Event()))
    _, client = harness.build(Conn(script=script))
    collector = Collector(client.updates())

    await collector.next()
    event = await collector.next()
    await collector.stop()

    assert event.timestamp == datetime(2026, 12, 4, 13, 45, 5, microsecond, tzinfo=UTC)


async def test_pings_and_empty_handshake_answer_give_no_event(harness):
    script = [
        sse({}),
        sse({"type": 6}),
        sse(snapshot_record()),
        sse({"type": 6}),
        sse(change_record("LapCount", {"CurrentLap": 1})),
        WaitFor(asyncio.Event()),
    ]
    _, client = harness.build(Conn(script=script))
    collector = Collector(client.updates())

    kinds = [(await collector.next()).kind for _ in range(2)]
    await collector.stop()

    assert kinds == ["snapshot", "change"]
    assert collector.queue.empty()


async def test_other_targets_are_ignored(harness):
    other = {"type": 1, "target": "other", "arguments": ["LapCount", {"CurrentLap": 9}, "2026-12-04T13:45:05Z"]}
    script = good_script(sse(other), sse(change_record("LapCount", {"CurrentLap": 1})), WaitFor(asyncio.Event()))
    _, client = harness.build(Conn(script=script))
    collector = Collector(client.updates())

    await collector.next()
    event = await collector.next()
    await collector.stop()

    assert event.change == {"CurrentLap": 1}


BAD_RECORDS = {
    "bad time stamp": good_script(sse(change_record("LapCount", {}, "garbage"))),
    "time stamp that is no text": good_script(sse(change_record("LapCount", {}, 5))),
    "time stamp with no zone": good_script(sse(change_record("LapCount", {}, "2026-12-04T13:45:05"))),
    "unknown type": good_script(sse({"type": 99})),
    "no type": good_script(sse({"foo": 1})),
    "handshake error": [sse({"error": "bad protocol"})],
    "snapshot error": [sse({}), sse({"type": 3, "invocationId": "0", "error": "boom"})],
    "snapshot result that is no object": [sse({}), sse({"type": 3, "invocationId": "0", "result": [1]})],
    "change with two arguments": good_script(sse({"type": 1, "target": "feed", "arguments": ["LapCount", {}]})),
    "change with a topic that is no text": good_script(
        sse({"type": 1, "target": "feed", "arguments": [5, {}, "2026-12-04T13:45:05Z"]})
    ),
}


@pytest.mark.parametrize("name", list(BAD_RECORDS))
async def test_bad_timestamp_unknown_type_and_error_records_raise_protocol_error(harness, name):
    _, client = harness.build(Conn(script=BAD_RECORDS[name]))
    collector = Collector(client.updates())

    with pytest.raises(FeedProtocolError):
        for _ in range(3):
            await collector.next()


@pytest.mark.parametrize("kind", [True, False, 6.0, 1.0, 3.0, 7.0, "6", None, [6]])
async def test_record_type_must_be_a_json_integer(harness, kind):
    # JSON true equals 1 and 6.0 equals 6 in Python, so only the exact type int is a record type.
    record = {"type": kind, "target": "feed", "arguments": ["LapCount", {}, "2026-12-04T13:45:05Z"]}
    script = good_script(sse(record), WaitFor(asyncio.Event()))
    _, client = harness.build(Conn(script=script))
    collector = Collector(client.updates())

    await collector.next()
    with pytest.raises(FeedProtocolError):
        await collector.next()


@pytest.mark.parametrize(
    "record", [snapshot_record(), {**snapshot_record(), "invocationId": "1"}], ids=["again", "id 1"]
)
async def test_second_completion_or_other_invocation_id_raises_protocol_error(harness, record):
    _, client = harness.build(Conn(script=good_script(sse(record), WaitFor(asyncio.Event()))))
    collector = Collector(client.updates())

    await collector.next()
    with pytest.raises(FeedProtocolError):
        await collector.next()


@pytest.mark.parametrize("invocation_id", ["1", "", 0, None, [], "00"])
async def test_a_first_completion_with_another_invocation_id_raises_protocol_error(harness, invocation_id):
    first = {**snapshot_record(), "invocationId": invocation_id}
    _, client = harness.build(Conn(script=[sse({}), sse(first), WaitFor(asyncio.Event())]))
    collector = Collector(client.updates())

    with pytest.raises(FeedProtocolError):
        await collector.next()


async def test_a_first_completion_without_an_invocation_id_raises_protocol_error(harness):
    record = snapshot_record()
    del record["invocationId"]
    _, client = harness.build(Conn(script=[sse({}), sse(record), WaitFor(asyncio.Event())]))
    collector = Collector(client.updates())

    with pytest.raises(FeedProtocolError):
        await collector.next()


async def test_feed_record_before_the_snapshot_is_dropped_and_counted(harness):
    early = [change_record("LapCount", {"CurrentLap": 1}), change_record("TimingData", {"Lines": {"1": {}}}), {"x": 1}]
    script = [
        sse({}),
        sse(early[0], early[1]),
        sse(snapshot_record()),
        sse(change_record("LapCount", {"CurrentLap": 2})),
    ]
    _, client = harness.build(Conn(script=[*script, WaitFor(asyncio.Event())]))
    collector = Collector(client.updates())

    snapshot, later = await collector.next(), await collector.next()
    await collector.stop()

    assert snapshot.kind == "snapshot"
    assert snapshot.state.dropped == 2
    assert snapshot.state.topics["TimingData"] == {"Lines": {}}
    assert "LapCount" not in snapshot.state.topics
    assert later.state.dropped == 2
    assert later.state.topics["LapCount"] == {"CurrentLap": 2}


async def test_the_early_drop_count_starts_again_on_each_connection(harness):
    early = sse(change_record("LapCount", {"CurrentLap": 1}))
    first = Conn(script=[sse({}), early, sse(snapshot_record())])
    second = Conn(script=[sse({}), sse(snapshot_record()), WaitFor(asyncio.Event())])
    _, client = harness.build(first, second)
    collector = Collector(client.updates())

    one = await collector.next()
    (await harness.sleep.arrived(2.0)).release()
    two = await collector.next()
    await collector.stop()

    assert (one.state.dropped, two.state.dropped) == (1, 0)


async def test_protocol_and_size_errors_are_not_retried(harness):
    too_large = [sse({}), b"x" * (MAX_LINE_BYTES + 1) + b"\n"]
    for script, error in ((BAD_RECORDS["unknown type"], FeedProtocolError), (too_large, FeedTooLargeError)):
        fake, client = harness.build(Conn(script=script), Conn())
        collector = Collector(client.updates())

        with pytest.raises(error):
            for _ in range(3):
                await collector.next()
        await collector.task

        assert fake.negotiates == 1
        assert harness.sleep.delays == []
        assert all(stream.closed for stream in fake.streams)


async def test_decode_error_inside_the_stream_raises_protocol_error_and_is_not_retried(harness):
    fake, client = harness.build(Conn(script=good_script(Raise(httpx.DecodingError("bad gzip")))), Conn())
    collector = Collector(client.updates())

    await collector.next()
    with pytest.raises(FeedProtocolError):
        await collector.next()

    assert fake.negotiates == 1
    assert 2.0 not in harness.sleep.delays


def change_with(stamp):
    return good_script(sse(change_record("LapCount", {}, stamp)), WaitFor(asyncio.Event()))


# Each case is a way to raise a FeedError, and the sites that map another exception (a JSON error, a
# decode error, a ValueError from the time stamp) come first. The text of such an exception can hold the payload.
RAISE_SITES: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
    "record that is not JSON": ({"script": good_script(b"data: {oops\n")}, {}),
    "record nested past the recursion limit": ({"script": good_script(f"data: {OPEN_LIST}\n".encode())}, {}),
    "stream bytes that are not UTF-8": ({"script": good_script(b"data: \xff\n")}, {}),
    "decode error inside the stream": ({"script": good_script(Raise(httpx.DecodingError("bad gzip")))}, {}),
    "time stamp that is no time": ({"script": change_with("garbage")}, {}),
    "time stamp that is no text": ({"script": change_with(5)}, {}),
    "negotiate answer with a bad coding": ({"negotiate_headers": {"content-encoding": "br"}}, {}),
    "negotiate answer that is not UTF-8": ({"negotiate_body": b'{"connectionToken":"\xff"}'}, {}),
    "negotiate answer that is not JSON": ({"negotiate_body": b"not json"}, {}),
    "stream answer with a bad coding": ({"stream_headers": {"content-encoding": "br"}}, {}),
    "negotiate answer over the cap": ({"negotiate_body": b" " * (MAX_ANSWER_BYTES + 1)}, {}),
    "refusal": ({"negotiate_status": 403}, {}),
    "list index that is no number": (
        {
            "script": [
                sse({}),
                sse(snapshot_record({"RaceControlMessages": {"Messages": [1]}})),
                sse(change_record("RaceControlMessages", {"Messages": {"x": 1}})),
            ]
        },
        {},
    ),
    "error record": ({"script": [sse({"error": "boom"})]}, {}),
    "drop after the last attempt": ({"negotiate_status": 503}, {"max_attempts": 1}),
}


@pytest.mark.parametrize("name", list(RAISE_SITES))
async def test_feed_errors_have_no_cause_and_no_context(harness, name):
    conn_args, policy = RAISE_SITES[name]
    _, client = harness.build(Conn(**conn_args), **policy)
    collector = Collector(client.updates())

    with pytest.raises(FeedError) as caught:
        for _ in range(4):
            await collector.next()

    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


COUNT_FIELDS = ("max_attempts", "max_pings", "max_connections")
SECONDS_FIELDS = (
    "answer_deadline_s",
    "healthy_after_s",
    "backoff_base_s",
    "backoff_cap_s",
    "outage_timeout_s",
    "ping_interval_s",
    "connect_timeout_s",
    "read_timeout_s",
)
BAD_COUNTS = [0, -1, True, False, 1.5, 5.0, "5", None]
BAD_SECONDS = [0, 0.0, -1, -0.5, math.nan, math.inf, -math.inf, True, "2", None]
BAD_POLICIES = [
    *[(name, value) for name in COUNT_FIELDS for value in BAD_COUNTS],
    *[(name, value) for name in SECONDS_FIELDS for value in BAD_SECONDS],
]


@pytest.mark.parametrize(("name", "value"), BAD_POLICIES, ids=lambda item: repr(item))
def test_feed_policy_rejects_bad_values(name, value):
    with pytest.raises(ValueError, match=name):
        FeedPolicy(**{name: value})


def test_feed_policy_rejects_a_backoff_base_over_the_cap():
    with pytest.raises(ValueError, match="backoff_base_s"):
        FeedPolicy(backoff_base_s=10.0, backoff_cap_s=5.0)


def test_feed_policy_accepts_the_defaults_integers_and_a_base_equal_to_the_cap():
    assert FeedPolicy() == FeedPolicy(max_attempts=5, backoff_base_s=2.0, backoff_cap_s=30.0)
    assert FeedPolicy(ping_interval_s=3, max_pings=1, max_attempts=1).ping_interval_s == 3
    assert FeedPolicy(backoff_base_s=5.0, backoff_cap_s=5.0).backoff_cap_s == 5.0
    assert FeedPolicy(read_timeout_s=0.001).read_timeout_s == 0.001
