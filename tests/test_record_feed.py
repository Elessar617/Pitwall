"""The feed recorder: every record of a data line is kept, the run ends at its end time, and no test leaves the process."""

import asyncio
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import record_feed

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "record_feed.py"
END_TEXT = "2026-12-06T16:30:00"
END = datetime(2026, 12, 6, 16, 30, tzinfo=UTC)
UID = 501


class FakeClock:
    """The wall clock of a run. It moves only when a test or a fake wait moves it."""

    def __init__(self, moment: datetime) -> None:
        self.moment = moment

    def now(self) -> datetime:
        return self.moment

    def advance(self, seconds: float) -> None:
        self.moment += timedelta(seconds=seconds)


class Waits:
    """A fake wait that records each request and moves the clock by a rule of the test."""

    def __init__(
        self, clock: FakeClock, *, jump_to_end_after: int | None = None, first_to: datetime | None = None
    ) -> None:
        self.clock = clock
        self.seen: list[float] = []
        self._jump_after = jump_to_end_after
        self._first_to = first_to

    async def __call__(self, seconds: float) -> None:
        self.seen.append(seconds)
        if self._first_to is not None and len(self.seen) == 1:
            self.clock.moment = self._first_to
        elif self._jump_after is not None and len(self.seen) >= self._jump_after:
            self.clock.moment = END
        else:
            self.clock.advance(seconds)


def record(topic: str, n: int) -> str:
    return json.dumps(
        {"type": 1, "target": "feed", "arguments": [topic, {"n": n}, "2026-12-06T12:00:00Z"]}, separators=(",", ":")
    )


def data_line(*records: str) -> bytes:
    return b"data:" + "".join(text + "\x1e" for text in records).encode() + b"\n"


class Stream(httpx.AsyncByteStream):
    """The body of one connection: the bytes, then the end of the stream or a wait for ever."""

    def __init__(self, body: bytes, hang: bool) -> None:
        self.body, self.hang = body, hang

    async def __aiter__(self):
        if self.body:
            yield self.body
        if self.hang:
            await asyncio.Event().wait()


class Server:
    """A fake feed. Connection k answers by `plans[k]`: a status for the negotiate, a body and a flag that hangs.

    `negotiate_answers[k]` replaces the JSON answer of the negotiate of connection k. `stream_status` is the status
    of each stream request. `stream_ids` and `post_ids` hold the `id` query value of each stream request and each post.
    """

    def __init__(
        self,
        *plans: tuple[int, bytes, bool],
        negotiate_answers: tuple[object, ...] = (),
        connection_id: str = "tok",
        stream_status: int = 200,
    ) -> None:
        self.plans = list(plans)
        self.negotiate_answers = negotiate_answers
        self.connection_id = connection_id
        self.stream_status = stream_status
        self.negotiates = 0
        self.posts: list[bytes] = []
        self.stream_ids: list[str | None] = []
        self.post_ids: list[str | None] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("negotiate"):
            self.negotiates += 1
            status, _, _ = self._plan()
            return httpx.Response(status, content=json.dumps(self._answer()).encode())
        if request.method == "GET":
            _, body, hang = self._plan()
            self.stream_ids.append(request.url.params.get("id"))
            return httpx.Response(self.stream_status, stream=Stream(body, hang))
        self.posts.append(request.content)
        self.post_ids.append(request.url.params.get("id"))
        return httpx.Response(200)

    def _answer(self) -> object:
        if self.negotiates <= len(self.negotiate_answers):
            return self.negotiate_answers[self.negotiates - 1]
        return {"connectionToken": self.connection_id}

    def _plan(self) -> tuple[int, bytes, bool]:
        return self.plans[min(self.negotiates, len(self.plans)) - 1]


def make_env(server: Server, clock: FakeClock, waits: Waits) -> record_feed.Env:
    return record_feed.Env(transport=server.transport(), now=clock.now, sleep=waits)


def raw_lines(out_dir: Path, n: int) -> list[str]:
    return (out_dir / f"raw-{n}.txt").read_text(encoding="utf-8").split("\n")[:-1]


def summary(out_dir: Path) -> dict:
    return json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))


async def run(tmp_path: Path, server: Server, start: datetime, waits_kwargs: dict | None = None) -> tuple[int, Waits]:
    clock = FakeClock(start)
    waits = Waits(clock, **(waits_kwargs or {}))
    code = await record_feed.main(tmp_path, END_TEXT, make_env(server, clock, waits))
    return code, waits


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


async def test_the_exit_code_is_0_with_a_record_and_1_without(tmp_path):
    empty = Server((200, b"", False))

    code, _ = await run(tmp_path, empty, END - timedelta(seconds=1), {"jump_to_end_after": 1})

    assert code == 1
    assert summary(tmp_path)["records"] == 0
    with pytest.raises(SystemExit) as bad_line:
        record_feed._parse(["only-one-argument"])
    assert bad_line.value.code == 2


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

    async with httpx.AsyncClient(transport=server.transport()) as client:
        await record_feed.ping_loop(client, "https://feed.invalid/x?id=tok", {}, END, env)

    assert waits.seen == [record_feed.PING_S] * 4
    assert server.posts == [b'{"type": 6}\x1e'] * 4


def test_remove_job_deletes_the_plist_before_it_boots_the_job_out(tmp_path):
    home, out_dir = tmp_path / "home", tmp_path / "out"
    agents = home / "Library" / "LaunchAgents"
    agents.mkdir(parents=True)
    out_dir.mkdir()
    plist = agents / "pitwall.test.plist"
    plist.write_text("x", encoding="utf-8")
    calls: list[tuple[list[str], bool]] = []

    def run_command(argv: list[str]) -> None:
        calls.append((argv, plist.exists()))

    first = record_feed.remove_job(out_dir, "pitwall.test", home=home, run=run_command, uid=UID)
    second = record_feed.remove_job(out_dir, "pitwall.test", home=home, run=run_command, uid=UID)

    expected = [record_feed.LAUNCHCTL, "bootout", f"gui/{UID}/pitwall.test"]
    assert calls == [(expected, False), (expected, False)]
    assert (first, second) == (True, True)
    assert not plist.exists()
    assert "job pitwall.test removes itself" in (out_dir / "log.txt").read_text(encoding="utf-8")


def test_the_command_line_takes_out_dir_end_and_remove_job():
    plain = record_feed._parse(["out", END_TEXT])
    with_job = record_feed._parse(["out", END_TEXT, "--remove-job", "label"])
    done = subprocess.run([sys.executable, "-I", str(SCRIPT), "--help"], capture_output=True, text=True, check=False)  # noqa: S603 - the command is a fixed list built in this test

    assert (plain.out_dir, plain.end_utc, plain.remove_job) == (Path("out"), END_TEXT, None)
    assert with_job.remove_job == "label"
    assert done.returncode == 0
    assert "OUT_DIR" in done.stdout.upper() or "out_dir" in done.stdout


def test_a_bad_end_time_exits_2_with_no_traceback(tmp_path, capsys):
    out_dir = tmp_path / "out"

    for end_text in ("notadate", "2026-12-06T16:30:00+02:00"):
        with pytest.raises(SystemExit) as refused:
            record_feed._parse([str(out_dir), end_text])
        assert refused.value.code == 2

    shown = capsys.readouterr().err
    assert "usage:" in shown
    assert "error:" in shown
    assert "Traceback" not in shown
    assert not out_dir.exists()


def test_an_end_time_with_no_offset_or_a_zero_offset_is_utc():
    for end_text in ("2026-12-06T16:30:00", "2026-12-06T16:30:00Z", "2026-12-06T16:30:00+00:00"):
        assert record_feed.parse_end_utc(end_text) == END
        assert record_feed._parse(["out", end_text]).end_utc == end_text


async def test_a_run_with_a_bad_end_time_makes_no_folder(tmp_path):
    out_dir = tmp_path / "out"

    with pytest.raises(ValueError, match="END_UTC"):
        await record_feed.main(out_dir, "notadate")

    assert not out_dir.exists()


async def test_a_record_too_deep_to_parse_counts_as_unparsed(tmp_path):
    depth = 100_000
    deep = '{"target":"feed","arguments":' + "[" * depth + "]" * depth + "}"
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


def make_cli_run(tmp_path: Path, server: Server) -> tuple[Path, record_feed.Env]:
    """Return an OUT_DIR and an env whose clock is one second before the end and jumps to it at the first wait."""
    clock = FakeClock(END - timedelta(seconds=1))
    return tmp_path / "out", make_env(server, clock, Waits(clock, jump_to_end_after=1))


def test_an_error_that_stops_the_run_still_writes_the_summary_and_removes_the_job(tmp_path, capsys):
    out_dir, env = make_cli_run(tmp_path, Server((200, data_line(record("A", 1)), False)))
    (out_dir / "raw-1.txt").mkdir(parents=True)
    removed: list[tuple[str, bool]] = []

    def fake_remove(path: Path, label: str) -> None:
        removed.append((label, (path / "summary.json").exists()))

    code = record_feed.cli([str(out_dir), END_TEXT, "--remove-job", "dev.pitwall.test"], env, remove=fake_remove)

    assert code == 3
    assert summary(out_dir)["connects"] == 1
    assert "IsADirectoryError" in capsys.readouterr().err
    assert removed == [("dev.pitwall.test", True)]


def test_the_first_error_is_named_when_the_summary_write_also_fails(tmp_path, capsys):
    out_dir, env = make_cli_run(tmp_path, Server((200, data_line(record("A", 1)), False)))
    (out_dir / "raw-1.txt").mkdir(parents=True)
    (out_dir / "summary.json").mkdir()
    removed: list[str] = []

    code = record_feed.cli(
        [str(out_dir), END_TEXT, "--remove-job", "dev.pitwall.test"], env, remove=lambda _, label: removed.append(label)
    )

    shown = capsys.readouterr().err
    assert code == 3
    assert "raw-1.txt" in shown
    assert "summary.json" in shown
    assert removed == ["dev.pitwall.test"]


def test_the_command_line_entry_returns_the_run_code_and_removes_the_job_last(tmp_path):
    out_dir, env = make_cli_run(tmp_path, Server((200, data_line(record("A", 1)), False)))
    removed: list[tuple[str, bool]] = []

    def fake_remove(path: Path, label: str) -> None:
        removed.append((label, (path / "summary.json").exists()))

    with_job = record_feed.cli([str(out_dir), END_TEXT, "--remove-job", "dev.x"], env, remove=fake_remove)
    empty_dir, empty_env = make_cli_run(tmp_path / "empty", Server((200, b"", False)))
    no_job = record_feed.cli([str(empty_dir), END_TEXT], empty_env, remove=fake_remove)

    assert (with_job, no_job) == (0, 1)
    assert removed == [("dev.x", True)]


def test_the_command_line_entry_exits_2_for_a_bad_end_time_and_keeps_the_job(tmp_path):
    removed: list[str] = []

    with pytest.raises(SystemExit) as refused:
        record_feed.cli(
            [str(tmp_path / "out"), "notadate", "--remove-job", "dev.x"], remove=lambda _, label: removed.append(label)
        )

    assert refused.value.code == 2
    assert removed == []
    assert not (tmp_path / "out").exists()


def test_the_script_exits_2_for_a_bad_end_time_with_no_traceback(tmp_path):
    command = [sys.executable, "-I", str(SCRIPT), str(tmp_path / "out"), "notadate"]
    done = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603 - the command is a fixed list built in this test

    assert done.returncode == 2
    assert "usage:" in done.stderr
    assert "Traceback" not in done.stderr
    assert not (tmp_path / "out").exists()


BAD_LABELS = {
    "dot-dot-slash": "../x",
    "slash": "a/b",
    "leading-dash": "-x",
    "leading-dot": ".x",
    "empty": "",
    "space": "a b",
    "line-feed": "a\nb",
    "nul": "a\x00b",
    "129-characters": "a" * 129,
    "trailing-line-feed": "a\n",
}
GOOD_LABEL = "dev.pitwall.record-2026-12-06_race"


@pytest.mark.parametrize("label", BAD_LABELS.values(), ids=BAD_LABELS.keys())
def test_a_bad_job_label_is_refused_before_any_change(tmp_path, label):
    home, out_dir = tmp_path / "home", tmp_path / "out"
    (home / "Library" / "LaunchAgents").mkdir(parents=True)
    (home / "Library" / "x.plist").write_text("x", encoding="utf-8")
    before = sorted(home.rglob("*"))
    ran: list[list[str]] = []

    def fail_remove(path: Path, name: str) -> None:
        pytest.fail("the job removal must not run")

    with pytest.raises(SystemExit) as refused:
        record_feed.cli([str(out_dir), END_TEXT, f"--remove-job={label}"], remove=fail_remove)
    with pytest.raises(ValueError, match="label"):
        record_feed.remove_job(out_dir, label, home=home, run=ran.append, uid=UID)

    assert refused.value.code == 2
    assert sorted(home.rglob("*")) == before
    assert (home / "Library" / "x.plist").exists()
    assert ran == []
    assert not out_dir.exists()


def test_a_launchd_label_is_accepted(tmp_path):
    home, out_dir = tmp_path / "home", tmp_path / "out"
    out_dir.mkdir()
    ran: list[list[str]] = []

    parsed = record_feed._parse([str(out_dir), END_TEXT, "--remove-job", GOOD_LABEL])
    record_feed.remove_job(out_dir, GOOD_LABEL, home=home, run=ran.append, uid=UID)

    assert parsed.remove_job == GOOD_LABEL
    assert ran == [[record_feed.LAUNCHCTL, "bootout", f"gui/{UID}/{GOOD_LABEL}"]]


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


def refuse_request(request: httpx.Request) -> httpx.Response:
    pytest.fail(f"a dry run sent a request: {request.url.path}")


def test_a_dry_run_prints_the_plan_and_changes_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    out_dir = tmp_path / "out"
    env = record_feed.Env(transport=httpx.MockTransport(refuse_request))

    def fail_remove(path: Path, label: str) -> None:
        pytest.fail("a dry run ran the job removal")

    argv = [str(out_dir), END_TEXT, "--remove-job", "dev.pitwall.test", "--dry-run"]
    code = record_feed.cli(argv, env, remove=fail_remove)

    shown = capsys.readouterr().out
    plist = tmp_path / "home" / "Library" / "LaunchAgents" / "dev.pitwall.test.plist"
    assert code == 0
    assert str(out_dir) in shown
    assert "2026-12-06T16:30:00+00:00" in shown
    assert str(record_feed.MAX_CONNECTS) in shown
    assert str(plist) in shown
    assert f"{record_feed.LAUNCHCTL} bootout gui/{os.getuid()}/dev.pitwall.test" in shown
    assert not out_dir.exists()
    assert list(tmp_path.iterdir()) == []


def test_a_dry_run_with_no_job_names_no_job_step(tmp_path, capsys):
    code = record_feed.cli([str(tmp_path / "out"), END_TEXT, "--dry-run"])

    shown = capsys.readouterr().out
    assert code == 0
    assert "2026-12-06T16:30:00+00:00" in shown
    assert "bootout" not in shown
    assert "plist" not in shown
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("bad", [["notadate"], [END_TEXT, "--remove-job", "../x"]], ids=["end", "label"])
def test_a_dry_run_still_exits_2_for_a_bad_end_time_or_label(tmp_path, bad):
    with pytest.raises(SystemExit) as refused:
        record_feed.cli([str(tmp_path / "out"), *bad, "--dry-run"])

    assert refused.value.code == 2


def test_a_keyboard_interrupt_still_removes_the_job(tmp_path):
    def interrupt(request: httpx.Request) -> httpx.Response:
        raise KeyboardInterrupt

    clock = FakeClock(END - timedelta(seconds=1))
    env = record_feed.Env(transport=httpx.MockTransport(interrupt), now=clock.now, sleep=Waits(clock))
    removed: list[str] = []
    argv = [str(tmp_path / "out"), END_TEXT, "--remove-job", "dev.pitwall.test"]

    with pytest.raises(KeyboardInterrupt):
        record_feed.cli(argv, env, remove=lambda _, label: removed.append(label))

    assert removed == ["dev.pitwall.test"]


def plist_is_a_folder(home: Path, out_dir: Path) -> tuple[str, str]:
    """Break the delete step. Return the step name and the exception type that the break raises."""
    plist = home / "Library" / "LaunchAgents" / "dev.pitwall.test.plist"
    plist.mkdir(parents=True)
    out_dir.mkdir()
    with pytest.raises(OSError) as raised:
        plist.unlink()
    return "delete the property list", type(raised.value).__name__


def log_cannot_be_written(home: Path, out_dir: Path) -> tuple[str, str]:
    """Break the log step: OUT_DIR is a regular file. Return the step name and the exception type."""
    out_dir.write_text("x", encoding="utf-8")
    with pytest.raises(OSError) as raised:
        (out_dir / "log.txt").open("a", encoding="utf-8")
    return "write the log line", type(raised.value).__name__


@pytest.mark.parametrize("breaker", [plist_is_a_folder, log_cannot_be_written], ids=lambda func: func.__name__)
def test_the_bootout_runs_after_a_failed_delete_or_log(tmp_path, capsys, breaker):
    home, out_dir = tmp_path / "home", tmp_path / "out"
    step, error_type = breaker(home, out_dir)
    ran: list[list[str]] = []

    done = record_feed.remove_job(out_dir, "dev.pitwall.test", home=home, run=ran.append, uid=UID)

    shown = capsys.readouterr().err
    assert ran == [[record_feed.LAUNCHCTL, "bootout", f"gui/{UID}/dev.pitwall.test"]]
    assert step in shown
    assert error_type in shown
    assert done is False


REMOVAL_FAILED = "the removal failed"
BOOTOUT = [[record_feed.LAUNCHCTL, "bootout", f"gui/{UID}/dev.pitwall.test"]]


def out_dir_cannot_be_made(tmp_path: Path, ran: list[list[str]]):
    """OUT_DIR is below a regular file. The removal is the real `remove_job` with a temporary home and a fake runner."""
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")

    def remove(path: Path, label: str) -> bool:
        return record_feed.remove_job(path, label, home=tmp_path / "home", run=ran.append, uid=UID)

    return blocker / "out", None, remove, ("Traceback", "NotADirectoryError"), BOOTOUT


def remove_raises(tmp_path: Path, ran: list[list[str]]):
    """The run is good and the removal raises. The traceback goes to stderr."""
    out_dir, env = make_cli_run(tmp_path, Server((200, data_line(record("A", 1)), False)))

    def remove(path: Path, label: str) -> None:
        raise OSError(REMOVAL_FAILED)

    return out_dir, env, remove, ("Traceback", f"OSError: {REMOVAL_FAILED}"), []


def remove_returns_false(tmp_path: Path, ran: list[list[str]]):
    """The run is good and the removal reports a failure."""
    out_dir, env = make_cli_run(tmp_path, Server((200, data_line(record("A", 1)), False)))
    return out_dir, env, lambda _, __: False, (), []


@pytest.mark.parametrize(
    "case", [out_dir_cannot_be_made, remove_raises, remove_returns_false], ids=lambda func: func.__name__
)
def test_a_failed_removal_exits_3(tmp_path, capsys, case):
    ran: list[list[str]] = []
    out_dir, env, remove, in_stderr, bootouts = case(tmp_path, ran)

    code = record_feed.cli([str(out_dir), END_TEXT, "--remove-job", "dev.pitwall.test"], env, remove=remove)

    shown = capsys.readouterr().err
    assert code == 3
    assert all(text in shown for text in in_stderr)
    assert ran == bootouts


def test_an_end_time_that_is_past_says_so_and_exits_1(tmp_path, capsys):
    server = Server((200, b"", False))
    clock = FakeClock(END + timedelta(seconds=1))
    env = make_env(server, clock, Waits(clock))
    removed: list[str] = []
    argv = [str(tmp_path / "out"), END_TEXT, "--remove-job", "dev.pitwall.test"]

    code = record_feed.cli(argv, env, remove=lambda _, label: removed.append(label))

    shown = capsys.readouterr().err
    assert code == 1
    assert removed == ["dev.pitwall.test"]
    assert "record_feed.py: the end time 2026-12-06T16:30:00+00:00 is not after the start" in shown
    assert "stop: the end time is not after the start" in (tmp_path / "out" / "log.txt").read_text(encoding="utf-8")
    assert summary(tmp_path / "out")["connects"] == 0
    assert (server.negotiates, server.stream_ids, server.posts) == (0, [], [])


def test_an_end_time_equal_to_the_start_is_not_after_it(tmp_path, capsys):
    clock = FakeClock(END)

    code = record_feed.cli([str(tmp_path / "out"), END_TEXT], make_env(Server((200, b"", False)), clock, Waits(clock)))

    assert (code, "is not after the start" in capsys.readouterr().err) == (1, True)


def test_an_end_time_after_the_start_gives_no_end_time_message(tmp_path, capsys):
    out_dir, env = make_cli_run(tmp_path, Server((200, data_line(record("A", 1)), False)))

    code = record_feed.cli([str(out_dir), END_TEXT], env)

    assert code == 0
    assert "is not after the start" not in capsys.readouterr().err
    assert "is not after the start" not in (out_dir / "log.txt").read_text(encoding="utf-8")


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
