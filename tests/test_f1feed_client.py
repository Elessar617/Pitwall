"""The feed client through updates(): negotiate, stream open, refusals, handshake, subscribe and events."""

import pytest
from f1feed_fakes import Collector, Conn, Harness

from pitwall.f1feed.errors import FeedProtocolError, FeedRefusedError, FeedTooLargeError
from pitwall.f1feed.limits import MAX_ANSWER_BYTES

BASE = "https://livetiming.formula1.com/signalrcore"


@pytest.fixture
async def harness():
    async with Harness() as built:
        yield built


async def test_negotiate_posts_the_signalrcore_url_and_reads_the_token(harness):
    fake, client = harness.build(Conn(conn_id="ab/c+1"))
    collector = Collector(client.updates())

    await fake.reached("stream").wait()
    await collector.stop()

    negotiate, opened = fake.requests[0], fake.requests[1]
    assert negotiate.method == "POST"
    assert str(negotiate.url) == f"{BASE}/negotiate?negotiateVersion=1"
    assert opened.method == "GET"
    assert str(opened.url.copy_with(query=None)) == BASE
    assert opened.url.params["id"] == "ab/c+1"
    assert opened.headers["accept"] == "text/event-stream"


async def test_no_request_carries_a_login_header_or_uses_a_banned_path(harness):
    fake, client = harness.build(Conn())
    collector = Collector(client.updates())

    await fake.reached("stream").wait()
    await collector.stop()

    assert fake.requests
    for request in fake.requests:
        assert "authorization" not in request.headers
        assert "cookie" not in request.headers
        assert not request.url.path.startswith("/signalr/")
        assert "/static/" not in request.url.path
        assert request.url.host == "livetiming.formula1.com"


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
