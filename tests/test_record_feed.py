"""The feed recorder: every record of a data line is kept, the run ends at its end time, and no test leaves the process."""

import json
import socket
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import record_feed
from deep_json import CLOSED_LIST
from record_feed_fakes import END, END_TEXT, FakeClock, Server, Stream, Waits, data_line, make_env, record, run, summary


def raw_lines(out_dir: Path, n: int) -> list[str]:
    return (out_dir / f"raw-{n}.txt").read_text(encoding="utf-8").split("\n")[:-1]


async def test_every_record_of_a_data_line_is_kept(tmp_path):
    texts = [record("Heartbeat", 1), record("TimingData", 2), record("WeatherData", 3)]
    server = Server((200, data_line(*texts), False))

    code, _ = await run(tmp_path, server, END - timedelta(seconds=1), {"jump_to_end_after": 1})

    assert raw_lines(tmp_path, 1) == texts
    assert summary(tmp_path)["records"] == 3
    assert summary(tmp_path)["feed_counts"] == {"Heartbeat": 1, "TimingData": 1, "WeatherData": 1}
    assert code == 0


async def test_records_around_unicode_line_breaks_are_kept(tmp_path):
    breaks = chr(0x2028) + chr(0x85) + chr(0x0B)
    first = record("A", 1).replace('"n":1', '"n":"x' + breaks + 'z"')
    server = Server((200, data_line(first, record("B", 2)), False))

    await run(tmp_path, server, END - timedelta(seconds=1), {"jump_to_end_after": 1})

    assert (tmp_path / "raw-1.txt").read_text(encoding="utf-8").split("\n")[:2] == [first, record("B", 2)]


async def test_the_recording_ends_at_the_end_time_when_no_line_comes(tmp_path):
    server = Server((200, data_line(record("A", 1)), True))

    # The stream gives one line and then waits for ever, so only the end time can end the run. The one real
    # timeout of this file is the 0.05 s between the fake clock and END.
    code, _ = await run(tmp_path, server, END - timedelta(seconds=0.05), {"jump_to_end_after": 1})

    log = (tmp_path / "log.txt").read_text(encoding="utf-8")
    assert "failed" not in log
    assert "connect 1 ended, 1 records" in log
    assert summary(tmp_path)["records"] == 1
    assert code == 0


async def test_the_summary_counts_each_record_in_the_raw_files(tmp_path):
    ends_by_itself = (200, data_line(record("A", 1), record("B", 2)), False)
    ends_at_the_end_time = (200, data_line(record("C", 3)), True)
    server = Server(ends_by_itself, ends_at_the_end_time)
    near_the_end = END - timedelta(seconds=0.05)

    await run(tmp_path, server, END - timedelta(seconds=100), {"first_to": near_the_end, "jump_to_end_after": 2})

    in_files = len(raw_lines(tmp_path, 1)) + len(raw_lines(tmp_path, 2))
    assert in_files == 3
    assert summary(tmp_path)["records"] == in_files
    assert summary(tmp_path)["connects"] == 2


async def test_a_failed_connection_is_logged_and_the_next_one_starts(tmp_path):
    server = Server((500, b"", False), (200, data_line(record("A", 1)), False))

    code, waits = await run(tmp_path, server, END - timedelta(seconds=1_000), {"jump_to_end_after": 2})

    log = (tmp_path / "log.txt").read_text(encoding="utf-8")
    assert "connect 1 failed: HTTPStatusError" in log
    assert waits.seen[0] == 5
    assert raw_lines(tmp_path, 2) == [record("A", 1)]
    assert code == 0


async def test_the_back_off_doubles_to_60_and_never_passes_the_end_time(tmp_path):
    failing = Server((500, b"", False))

    _, waits = await run(tmp_path, failing, END - timedelta(seconds=1_000))
    short_tmp = tmp_path / "short"
    _, short = await run(short_tmp, Server((500, b"", False)), END - timedelta(seconds=3))

    assert waits.seen[:6] == [5, 10, 20, 40, 60, 60]
    assert max(waits.seen) == 60
    assert short.seen == [3.0]


async def test_the_recorder_makes_at_most_max_connects_connections(tmp_path):
    failing = Server((500, b"", False))

    code, _ = await run(tmp_path, failing, END - timedelta(days=30))

    assert record_feed.MAX_CONNECTS == 40
    assert failing.negotiates == record_feed.MAX_CONNECTS
    assert summary(tmp_path)["connects"] == record_feed.MAX_CONNECTS
    assert code == 1


async def test_the_ping_loop_posts_until_the_end_time():
    server = Server((200, b"", False))
    clock = FakeClock(END - timedelta(seconds=35))
    waits = Waits(clock)
    env = make_env(server, clock, waits)
    failures: list[Exception] = []

    async with httpx.AsyncClient(transport=server.transport()) as client:
        await record_feed.ping_loop(client, "https://feed.invalid/x?id=tok", {}, END, env, on_failure=failures.append)

    assert waits.seen == [record_feed.PING_S] * 4
    assert server.posts == [b'{"type": 6}\x1e'] * 4
    assert failures == []


async def test_a_run_with_a_bad_end_time_makes_no_folder(tmp_path):
    out_dir = tmp_path / "out"

    with pytest.raises(ValueError, match="END_UTC"):
        await record_feed.main(out_dir, "notadate")

    assert not out_dir.exists()


async def test_a_record_too_deep_to_parse_counts_as_unparsed(tmp_path):
    deep = '{"target":"feed","arguments":' + CLOSED_LIST + "}"
    server = Server((200, data_line(deep, record("TimingData", 2)), False))

    code, _ = await run(tmp_path, server, END - timedelta(seconds=1), {"jump_to_end_after": 1})

    assert raw_lines(tmp_path, 1) == [deep, record("TimingData", 2)]
    assert summary(tmp_path)["feed_counts"] == {"<unparsed>": 1, "TimingData": 1}
    assert code == 0


BAD_NEGOTIATE_ANSWERS = {
    "null": None,
    "list": [],
    "text": "x",
    "number": 5,
    "no_token": {},
    "empty_token": {"connectionToken": ""},
}


@pytest.mark.parametrize("answer", BAD_NEGOTIATE_ANSWERS.values(), ids=BAD_NEGOTIATE_ANSWERS.keys())
async def test_a_bad_negotiate_answer_fails_only_that_connection(tmp_path, answer):
    server = Server((200, b"", False), (200, data_line(record("A", 1)), False), negotiate_answers=(answer,))

    code, waits = await run(tmp_path, server, END - timedelta(seconds=1_000), {"jump_to_end_after": 2})

    log = (tmp_path / "log.txt").read_text(encoding="utf-8")
    assert "connect 1 failed:" in log
    assert waits.seen[0] == 5
    assert raw_lines(tmp_path, 2) == [record("A", 1)]
    assert code == 0


async def test_the_token_goes_to_the_stream_and_the_posts_as_a_query_value(tmp_path):
    odd_id = "a&b=c d"
    server = Server((200, b"", False), connection_id=odd_id)

    await run(tmp_path, server, END - timedelta(seconds=1), {"jump_to_end_after": 1})

    assert server.stream_ids == [odd_id]
    assert server.post_ids[:2] == [odd_id, odd_id]


async def test_feed_counts_hold_only_known_topics(tmp_path):
    unknown = [record(f"Unknown{n}", n) for n in range(2_000)]
    server = Server((200, data_line(*unknown, record("TimingData", 1)), False))

    code, _ = await run(tmp_path, server, END - timedelta(seconds=1), {"jump_to_end_after": 1})

    assert summary(tmp_path)["feed_counts"] == {"<other>": 2_000, "TimingData": 1}
    assert code == 0


def sized_record(topic: str, size: int) -> str:
    """A feed record of exactly `size` characters."""
    base = json.dumps({"target": "feed", "arguments": [topic], "pad": ""}, separators=(",", ":"))
    return base.replace('"pad":""', '"pad":"' + "x" * (size - len(base)) + '"')


async def test_the_recording_stops_at_the_byte_cap(tmp_path):
    texts = [sized_record("TimingData", 59) for _ in range(3)]
    server = Server((200, data_line(*texts), False))
    clock = FakeClock(END - timedelta(seconds=1_000))
    env = record_feed.Env(transport=server.transport(), now=clock.now, sleep=Waits(clock), max_raw_bytes=100)

    code = await record_feed.main(tmp_path, END_TEXT, env)

    assert raw_lines(tmp_path, 1) == texts[:2]
    assert "stop: byte cap" in (tmp_path / "log.txt").read_text(encoding="utf-8")
    assert server.negotiates == 1
    assert summary(tmp_path)["connects"] == 1
    assert summary(tmp_path)["records"] == 2
    assert code == 0


def test_the_default_byte_cap_is_256_mib():
    assert record_feed.MAX_RAW_BYTES == 268_435_456
    assert record_feed.Env().max_raw_bytes == record_feed.MAX_RAW_BYTES


async def test_the_log_holds_no_stream_address_or_token(tmp_path):
    server = Server((200, b"", False), connection_id="TOKEN-123", stream_status=500)

    await run(tmp_path, server, END - timedelta(seconds=1), {"jump_to_end_after": 1})

    log = (tmp_path / "log.txt").read_text(encoding="utf-8")
    assert "connect 1 failed: HTTPStatusError: 500" in log
    assert "TOKEN-123" not in log
    assert "https://" not in log


async def test_a_failure_that_has_no_status_is_logged_by_its_type_only(tmp_path):
    server = Server((200, b"", False), negotiate_answers=("TOKEN-123",))

    await run(tmp_path, server, END - timedelta(seconds=1), {"jump_to_end_after": 1})

    failed = [line for line in (tmp_path / "log.txt").read_text(encoding="utf-8").splitlines() if "failed" in line]
    assert [line.split(" ", 1)[1] for line in failed] == ["connect 1 failed: FeedProtocolError"]


def test_the_module_text_warns_that_a_raw_file_holds_the_records_as_sent():
    text = " ".join((record_feed.__doc__ or "").split())

    assert "raw-N.txt holds each record as the feed sent it, control characters included" in text
    assert "must not print the file to a terminal as it is" in text


async def test_a_negotiate_answer_past_the_cap_fails_only_that_connection(tmp_path):
    big = {"connectionToken": "a" * 70_000}
    server = Server((200, b"", False), (200, data_line(record("A", 1)), False), negotiate_answers=(big,))

    code, waits = await run(tmp_path, server, END - timedelta(seconds=1_000), {"jump_to_end_after": 2})

    log = (tmp_path / "log.txt").read_text(encoding="utf-8")
    assert "connect 1 failed: FeedTooLargeError" in log
    assert waits.seen[0] == 5
    assert raw_lines(tmp_path, 2) == [record("A", 1)]
    assert code == 0


async def test_the_longest_token_under_the_cap_reaches_the_stream(tmp_path):
    size = 16_384 - len(json.dumps({"connectionToken": ""}))
    token = "&" * size
    answer = {"connectionToken": token}
    assert len(json.dumps(answer).encode()) == 16_384
    server = Server((200, data_line(record("A", 1)), False), negotiate_answers=(answer,))

    code, _ = await run(tmp_path, server, END - timedelta(seconds=1), {"jump_to_end_after": 1})

    assert server.stream_ids == [token]
    assert raw_lines(tmp_path, 1) == [record("A", 1)]
    assert code == 0


async def test_a_negotiate_content_encoding_that_is_refused_fails_only_that_connection(tmp_path):
    server = Server((200, b"", False), (200, data_line(record("A", 1)), False))

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("negotiate") and server.negotiates == 0:
            server.negotiates += 1
            return httpx.Response(200, headers={"Content-Encoding": "gzip, gzip"}, stream=Stream(b"x", False))
        return server._handle(request)

    clock = FakeClock(END - timedelta(seconds=1_000))
    waits = Waits(clock, jump_to_end_after=2)
    env = record_feed.Env(transport=httpx.MockTransport(handle), now=clock.now, sleep=waits)

    code = await record_feed.main(tmp_path, END_TEXT, env)

    assert "connect 1 failed: DecodingError" in (tmp_path / "log.txt").read_text(encoding="utf-8")
    assert raw_lines(tmp_path, 2) == [record("A", 1)]
    assert code == 0


# The name of the error in the log, and the negotiate answer that gives it.
UNREADABLE_ANSWERS = {
    "InvalidURL": (302, {"location": "mailto:a"}, b""),
    "UnicodeDecodeError": (200, {}, b'{"connectionToken":"\xff"}'),
}


@pytest.mark.parametrize("error", UNREADABLE_ANSWERS)
async def test_a_negotiate_answer_that_cannot_be_read_fails_only_that_connection(tmp_path, error):
    status, headers, body = UNREADABLE_ANSWERS[error]
    server = Server((200, b"", False), (200, data_line(record("A", 1)), False))

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("negotiate") and server.negotiates == 0:
            server.negotiates += 1
            return httpx.Response(status, headers=headers, stream=Stream(body, False))
        return server._handle(request)

    clock = FakeClock(END - timedelta(seconds=1_000))
    waits = Waits(clock, jump_to_end_after=2)
    env = record_feed.Env(transport=httpx.MockTransport(handle), now=clock.now, sleep=waits)

    code = await record_feed.main(tmp_path, END_TEXT, env)

    assert f"connect 1 failed: {error}" in (tmp_path / "log.txt").read_text(encoding="utf-8")
    assert raw_lines(tmp_path, 2) == [record("A", 1)]
    assert code == 0


@pytest.mark.parametrize("charset", ["uu_codec", "rot_13", "utf_16"])
async def test_the_negotiate_answer_is_utf_8_whatever_charset_it_names(tmp_path, charset):
    server = Server((200, data_line(record("A", 1)), False))

    def handle(request: httpx.Request) -> httpx.Response:
        response = server._handle(request)
        response.headers["content-type"] = f"application/json; charset={charset}"
        return response

    clock = FakeClock(END - timedelta(seconds=1_000))
    waits = Waits(clock, jump_to_end_after=1)
    env = record_feed.Env(transport=httpx.MockTransport(handle), now=clock.now, sleep=waits)

    code = await record_feed.main(tmp_path, END_TEXT, env)

    assert raw_lines(tmp_path, 1) == [record("A", 1)]
    assert code == 0


async def test_a_feed_record_with_spaces_is_counted(tmp_path):
    spaced = '{"type": 1, "target": "feed", "arguments": ["TimingData", {}, "2026-12-06T13:00:00Z"]}'

    await run(tmp_path, Server((200, data_line(spaced), False)), END - timedelta(seconds=1), {"jump_to_end_after": 1})

    assert summary(tmp_path)["feed_counts"] == {"TimingData": 1}


async def test_a_record_that_is_not_a_feed_record_is_not_counted(tmp_path):
    other_target = '{"type": 1, "target": "other", "arguments": ["TimingData", "feed"]}'
    texts = [other_target, '{"type": 3, "invocationId": "feed"}', '["feed"]', record("Heartbeat", 1)]

    await run(tmp_path, Server((200, data_line(*texts), False)), END - timedelta(seconds=1), {"jump_to_end_after": 1})

    assert summary(tmp_path)["records"] == 4
    assert summary(tmp_path)["feed_counts"] == {"Heartbeat": 1}


async def test_a_text_with_feed_that_is_not_json_counts_as_unparsed(tmp_path):
    server = Server((200, data_line('{"target": "feed", "arguments": ['), False))

    await run(tmp_path, server, END - timedelta(seconds=1), {"jump_to_end_after": 1})

    assert summary(tmp_path)["feed_counts"] == {"<unparsed>": 1}


async def test_a_negotiate_error_status_is_logged_before_the_token_is_read(tmp_path):
    server = Server(
        (503, b"", False), (200, data_line(record("A", 1)), False), negotiate_answers=("not a token object",)
    )

    await run(tmp_path, server, END - timedelta(seconds=1_000), {"jump_to_end_after": 2})

    assert "connect 1 failed: HTTPStatusError: 503" in (tmp_path / "log.txt").read_text(encoding="utf-8")


async def test_the_recorder_builds_each_http_client_with_trust_env_false(tmp_path, monkeypatch):
    made: list[httpx.AsyncClient] = []

    class Spy(httpx.AsyncClient):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            made.append(self)

    monkeypatch.setattr(record_feed.httpx, "AsyncClient", Spy)
    server = Server((200, data_line(record("Heartbeat", 1)), False))

    await run(tmp_path, server, END - timedelta(seconds=1), {"jump_to_end_after": 1})

    assert made
    assert [client.trust_env for client in made] == [False] * len(made)


@pytest.fixture
def blocked_lookup(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Make each name lookup wait for up to 5 s, and let the lookup threads go at the end of the test."""
    release = threading.Event()

    def block(*args: Any, **kwargs: Any) -> list[Any]:
        release.wait(5)
        return []

    monkeypatch.setattr(socket, "getaddrinfo", block)
    yield
    release.set()


def test_the_command_line_entry_ends_on_time_and_removes_the_job_when_a_name_lookup_blocks(tmp_path, blocked_lookup):
    end_text = (datetime.now(UTC) + timedelta(seconds=0.5)).isoformat()
    removed: list[str] = []
    started = time.monotonic()

    code = record_feed.cli(
        [str(tmp_path / "out"), end_text, "--remove-job", "dev.x"],
        remove=lambda _, label: removed.append(label) or True,
    )

    assert time.monotonic() - started < 2.5
    assert (code, removed) == (1, ["dev.x"])
