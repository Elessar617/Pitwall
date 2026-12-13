"""The feed recorder: every record of a data line is kept, the run ends at its end time, and no test leaves the process."""

import asyncio
import json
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
    """A fake feed. Connection k answers by `plans[k]`: a status for the negotiate, a body and a flag that hangs."""

    def __init__(self, *plans: tuple[int, bytes, bool]) -> None:
        self.plans = list(plans)
        self.negotiates = 0
        self.posts: list[bytes] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("negotiate"):
            self.negotiates += 1
            status, _, _ = self._plan()
            return httpx.Response(status, json={"connectionToken": "tok"})
        if request.method == "GET":
            _, body, hang = self._plan()
            return httpx.Response(200, stream=Stream(body, hang))
        self.posts.append(request.content)
        return httpx.Response(200)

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
    server = Server((200, data_line(record("A", 1), record("B", 2), record("C", 3)), False))

    code, _ = await run(tmp_path, server, END - timedelta(seconds=1), {"jump_to_end_after": 1})

    assert raw_lines(tmp_path, 1) == [record("A", 1), record("B", 2), record("C", 3)]
    assert summary(tmp_path)["records"] == 3
    assert summary(tmp_path)["feed_counts"] == {"A": 1, "B": 1, "C": 1}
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

    record_feed.remove_job(out_dir, "pitwall.test", home=home, run=run_command, uid=UID)
    record_feed.remove_job(out_dir, "pitwall.test", home=home, run=run_command, uid=UID)

    expected = [record_feed.LAUNCHCTL, "bootout", f"gui/{UID}/pitwall.test"]
    assert calls == [(expected, False), (expected, False)]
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
