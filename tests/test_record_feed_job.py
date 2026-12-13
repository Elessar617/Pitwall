"""The command line and the job removal of the feed recorder: the exit codes, the dry run and the launchd job steps."""

import contextlib
import io
import os
import subprocess
import sys
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import record_feed
from record_feed_fakes import END, END_TEXT, FakeClock, Server, Waits, data_line, make_env, record, run, summary

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "record_feed.py"


UID = 501


async def test_the_exit_code_is_0_with_a_record_and_1_without(tmp_path):
    empty = Server((200, b"", False))

    code, _ = await run(tmp_path, empty, END - timedelta(seconds=1), {"jump_to_end_after": 1})

    assert code == 1
    assert summary(tmp_path)["records"] == 0
    with pytest.raises(SystemExit) as bad_line:
        record_feed._parse(["only-one-argument"])
    assert bad_line.value.code == 2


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

    def fake_remove(path: Path, label: str) -> bool:
        removed.append((label, (path / "summary.json").exists()))
        return True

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


def test_the_bootout_runs_when_the_delete_raises_an_error_that_is_not_an_os_error(tmp_path):
    ran: list[list[str]] = []

    with pytest.raises(ValueError, match="null"):
        record_feed.remove_job(
            tmp_path / "out", "dev.pitwall.test", home=tmp_path / "bad\0home", run=ran.append, uid=UID
        )

    assert ran == [[record_feed.LAUNCHCTL, "bootout", f"gui/{UID}/dev.pitwall.test"]]


class ClosedStderr(io.StringIO):
    """A stderr whose pipe is closed: each write raises BrokenPipeError."""

    def write(self, text: str, /) -> int:
        raise BrokenPipeError


def test_the_bootout_runs_when_stderr_is_closed(tmp_path):
    home, out_dir = tmp_path / "home", tmp_path / "out"
    plist_is_a_folder(home, out_dir)
    ran: list[list[str]] = []

    with contextlib.redirect_stderr(ClosedStderr()), pytest.raises(BrokenPipeError):
        record_feed.remove_job(out_dir, "dev.pitwall.test", home=home, run=ran.append, uid=UID)

    assert ran == [[record_feed.LAUNCHCTL, "bootout", f"gui/{UID}/dev.pitwall.test"]]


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

    def fake_remove(path: Path, label: str) -> bool:
        removed.append(label)
        return True

    code = record_feed.cli(argv, env, remove=fake_remove)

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


def break_the_delete_step(monkeypatch: pytest.MonkeyPatch, error: BaseException) -> None:
    def raise_error(label: str, home: Path | None = None) -> Path:
        raise error

    monkeypatch.setattr(record_feed, "_plist_path", raise_error)


def break_the_log_step(monkeypatch: pytest.MonkeyPatch, error: BaseException) -> None:
    def raise_error(out_dir: Path, env: record_feed.Env, text: str) -> None:
        raise error

    monkeypatch.setattr(record_feed, "log", raise_error)


@pytest.mark.parametrize("error_class", [KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("breaker", [break_the_delete_step, break_the_log_step], ids=["delete", "log"])
def test_the_bootout_runs_when_a_removal_step_raises_a_base_exception(tmp_path, monkeypatch, breaker, error_class):
    ran: list[list[str]] = []
    breaker(monkeypatch, error_class())

    with pytest.raises(error_class):
        record_feed.remove_job(tmp_path / "out", "dev.pitwall.test", home=tmp_path / "home", run=ran.append, uid=UID)

    assert ran == BOOTOUT


BOOTOUT_FAILED = "record_feed.py: job removal step 'boot the job out' failed: "


def failing_runner(error: Exception, ran: list[list[str]]) -> Callable[[list[str]], None]:
    def run_command(argv: list[str]) -> None:
        ran.append(argv)
        raise error

    return run_command


def error_name(error: BaseException) -> str:
    return type(error).__name__


BOOTOUT_ERRORS = {
    "OSError": OSError("launchctl is gone"),
    "TimeoutExpired": subprocess.TimeoutExpired("launchctl", 30.0),
    "ValueError": ValueError("bad argument"),
}


@pytest.mark.parametrize("second", [BOOTOUT_ERRORS["OSError"], BOOTOUT_ERRORS["TimeoutExpired"]], ids=error_name)
@pytest.mark.parametrize("first", [KeyboardInterrupt(), SystemExit(), ValueError("in flight")], ids=error_name)
def test_a_failed_bootout_never_replaces_an_exception_in_flight(tmp_path, monkeypatch, capsys, first, second):
    ran: list[list[str]] = []
    break_the_delete_step(monkeypatch, first)

    with pytest.raises(type(first)) as reached:
        record_feed.remove_job(
            tmp_path / "out", "dev.pitwall.test", home=tmp_path / "home", run=failing_runner(second, ran), uid=UID
        )

    assert reached.value is first
    assert ran == BOOTOUT
    assert capsys.readouterr().err.splitlines() == [BOOTOUT_FAILED + type(second).__name__]


@pytest.mark.parametrize("error", BOOTOUT_ERRORS.values(), ids=BOOTOUT_ERRORS.keys())
def test_a_failed_bootout_with_no_exception_in_flight_gives_false_and_one_stderr_line(tmp_path, capsys, error):
    ran: list[list[str]] = []
    (tmp_path / "out").mkdir()

    done = record_feed.remove_job(
        tmp_path / "out", "dev.pitwall.test", home=tmp_path / "home", run=failing_runner(error, ran), uid=UID
    )

    assert done is False
    assert ran == BOOTOUT
    assert capsys.readouterr().err.splitlines() == [BOOTOUT_FAILED + type(error).__name__]


def test_a_closed_stderr_does_not_hide_a_failed_bootout(tmp_path):
    ran: list[list[str]] = []
    (tmp_path / "out").mkdir()
    runner = failing_runner(OSError("launchctl is gone"), ran)

    with contextlib.redirect_stderr(ClosedStderr()):
        done = record_feed.remove_job(tmp_path / "out", "dev.pitwall.test", home=tmp_path / "home", run=runner, uid=UID)

    assert done is False
    assert ran == BOOTOUT


@pytest.mark.parametrize("in_flight", [False, True], ids=["bootout-only", "exception-in-flight"])
def test_a_closed_stderr_stream_does_not_make_the_bootout_raise(tmp_path, monkeypatch, in_flight):
    ran: list[list[str]] = []
    runner = failing_runner(OSError("launchctl is gone"), ran)
    first = KeyboardInterrupt()
    stream = io.StringIO()
    stream.close()

    with contextlib.redirect_stderr(stream):
        if in_flight:
            break_the_delete_step(monkeypatch, first)
            with pytest.raises(KeyboardInterrupt) as reached:
                record_feed.remove_job(
                    tmp_path / "out", "dev.pitwall.test", home=tmp_path / "home", run=runner, uid=UID
                )
            assert reached.value is first
        else:
            assert record_feed._bootout(runner, "dev.pitwall.test", UID) is False

    assert ran == BOOTOUT


def test_cli_exits_3_with_one_stderr_line_when_only_the_bootout_fails(tmp_path, capsys):
    out_dir, env = make_cli_run(tmp_path, Server((200, data_line(record("A", 1)), False)))
    ran: list[list[str]] = []
    runner = failing_runner(OSError("launchctl is gone"), ran)

    def remove(path: Path, label: str) -> bool:
        return record_feed.remove_job(path, label, home=tmp_path / "home", run=runner, uid=UID)

    code = record_feed.cli([str(out_dir), END_TEXT, "--remove-job", "dev.pitwall.test"], env, remove=remove)

    shown = capsys.readouterr().err
    assert code == 3
    assert shown.splitlines() == [BOOTOUT_FAILED + "OSError"]
    assert "Traceback" not in shown
    assert ran == BOOTOUT


def test_the_launchctl_runner_gives_subprocess_a_time_limit(monkeypatch):
    calls: list[tuple[list[str], dict[str, object]]] = []

    def fake_run(argv: list[str], **kwargs: object) -> None:
        calls.append((argv, kwargs))

    monkeypatch.setattr(subprocess, "run", fake_run)

    record_feed._run_launchctl(BOOTOUT[0])

    assert record_feed.BOOTOUT_TIMEOUT_S == 30.0
    assert calls == [(BOOTOUT[0], {"check": False, "timeout": record_feed.BOOTOUT_TIMEOUT_S})]


def test_a_bootout_that_times_out_is_a_failed_bootout(tmp_path, monkeypatch, capsys):
    def time_out(argv: list[str], **kwargs: object) -> None:
        raise subprocess.TimeoutExpired(argv, 30.0)

    monkeypatch.setattr(subprocess, "run", time_out)
    (tmp_path / "out").mkdir()

    def remove(path: Path, label: str) -> bool:
        return record_feed.remove_job(path, label, home=tmp_path / "home", uid=UID)

    direct = remove(tmp_path / "out", "dev.pitwall.test")
    direct_err = capsys.readouterr().err
    out_dir, env = make_cli_run(tmp_path, Server((200, data_line(record("A", 1)), False)))
    code = record_feed.cli([str(out_dir), END_TEXT, "--remove-job", "dev.pitwall.test"], env, remove=remove)

    assert direct is False
    assert direct_err == BOOTOUT_FAILED + "TimeoutExpired\n"
    assert code == 3
    assert capsys.readouterr().err == BOOTOUT_FAILED + "TimeoutExpired\n"


NOT_TRUE_RESULTS = {"None": None, "False": False, "0": 0, "1": 1, "yes": "yes", "empty-list": []}


@pytest.mark.parametrize("result", NOT_TRUE_RESULTS.values(), ids=NOT_TRUE_RESULTS.keys())
def test_a_removal_result_that_is_not_true_exits_3(tmp_path, result):
    out_dir, env = make_cli_run(tmp_path, Server((200, data_line(record("A", 1)), False)))

    code = record_feed.cli(
        [str(out_dir), END_TEXT, "--remove-job", "dev.pitwall.test"], env, remove=lambda _, __: result
    )

    assert code == 3


def test_a_removal_result_of_true_keeps_the_run_code(tmp_path):
    good_dir, good_env = make_cli_run(tmp_path / "good", Server((200, data_line(record("A", 1)), False)))
    empty_dir, empty_env = make_cli_run(tmp_path / "empty", Server((200, b"", False)))
    argv = [END_TEXT, "--remove-job", "dev.pitwall.test"]

    with_record = record_feed.cli([str(good_dir), *argv], good_env, remove=lambda _, __: True)
    with_none = record_feed.cli([str(empty_dir), *argv], empty_env, remove=lambda _, __: True)

    assert (with_record, with_none) == (0, 1)


NO_HOME_TEXT = "Could not determine home directory."


def no_home_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    def raise_error() -> Path:
        raise RuntimeError(NO_HOME_TEXT)

    monkeypatch.setattr(Path, "home", raise_error)


def test_a_dry_run_with_no_home_folder_prints_the_plan_and_exits_0(tmp_path, monkeypatch, capsys):
    no_home_folder(monkeypatch)

    code = record_feed.cli([str(tmp_path / "out"), END_TEXT, "--remove-job", "dev.pitwall.test", "--dry-run"])

    shown = capsys.readouterr()
    assert code == 0
    assert "remove job: the home folder is unknown, so the property list cannot be named" in shown.out.splitlines()
    assert f"remove job: run {record_feed.LAUNCHCTL} bootout gui/{os.getuid()}/dev.pitwall.test" in shown.out
    assert shown.err == ""


def test_a_real_removal_with_no_home_folder_exits_3_and_still_boots_the_job_out(tmp_path, monkeypatch, capsys):
    no_home_folder(monkeypatch)
    out_dir, env = make_cli_run(tmp_path, Server((200, data_line(record("A", 1)), False)))
    ran: list[list[str]] = []

    def remove(path: Path, label: str) -> bool:
        return record_feed.remove_job(path, label, run=ran.append, uid=UID)

    code = record_feed.cli([str(out_dir), END_TEXT, "--remove-job", "dev.pitwall.test"], env, remove=remove)

    assert code == 3
    assert "Traceback" in capsys.readouterr().err
    assert ran == BOOTOUT
