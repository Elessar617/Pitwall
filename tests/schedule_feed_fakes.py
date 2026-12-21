"""Fakes of the feed recorder scheduler tests: a fixed clock and zone, a race maker and the guard against the real world."""

import contextlib
import io
import os
import plistlib
import socket
import subprocess
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
import schedule_feed_recorder as sched
import schedule_feed_refresh as refresh_script

from pitwall.models import Circuit, Race

# The fixed clock of a test, and the fixed zone (UTC+4, no daylight saving). A test that needs more says so.
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
TZ = timezone(timedelta(hours=4))
UID = 501
# A race start that lies past each window of a test, so a kind that a test leaves out gives no job.
FAR = datetime(2030, 1, 1, tzinfo=UTC)
STUB_CIRCUIT = Circuit("stub", "https://example.invalid/stub", "Stub Circuit", 0.0, 0.0, "Stub", "Stubland")


def at(day: int, hour: int, minute: int = 0, second: int = 0, month: int = 12) -> datetime:
    """A UTC time of 2026."""
    return datetime(2026, month, day, hour, minute, second, tzinfo=UTC)


def make_race(season: int = 2026, round_number: int = 23, name: str = "Stub Grand Prix", **starts: datetime) -> Race:
    """A race with the given session starts. A session that the call leaves out is None. The race start is FAR."""
    fields: dict[str, datetime | None] = {
        "fp1": None,
        "fp2": None,
        "fp3": None,
        "qualifying": None,
        "sprint": None,
        "sprint_qualifying": None,
        "start": FAR,
    }
    fields.update(starts)
    return Race(
        season=season,
        round=round_number,
        url="https://example.invalid/race",
        race_name=name,
        circuit=STUB_CIRCUIT,
        **fields,
    )


def abu_dhabi_weekend() -> Race:
    """The race weekend of the SPEC examples (season 2026, round 23)."""
    return make_race(fp1=at(4, 9, 30), fp2=at(4, 13), fp3=at(5, 10, 30), qualifying=at(5, 14), start=at(6, 13))


@contextlib.contextmanager
def locked_folder(path: Path) -> Iterator[Path]:
    """A new empty folder with mode 0600, so a stat below it fails with errno 13.

    The folder keeps the owner read bit, because `rm_rf` of pytest must open a folder to delete it. A hard kill skips
    `finally`, and pytest then cannot delete a folder with mode 000 or 0200. The folder must stay empty: with no search bit
    pytest cannot remove an entry of it. The mode is 0700 again after the `with` block.
    """
    path.mkdir()
    path.chmod(0o600)
    try:
        yield path
    finally:
        path.chmod(0o700)


def _refuse(name: str):
    def refuse(*args: object, **kwargs: object) -> None:
        pytest.fail(f"a test reached the real world through {name}")

    return refuse


@pytest.fixture
def no_real_world(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Give the test an empty home folder, and fail it when a command path starts a program, looks up a name or opens a connection."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(subprocess, "run", _refuse("subprocess.run"))
    monkeypatch.setattr(subprocess, "Popen", _refuse("subprocess.Popen"))
    monkeypatch.setattr(os, "system", _refuse("os.system"))
    monkeypatch.setattr(os, "posix_spawn", _refuse("os.posix_spawn"))
    monkeypatch.setattr(os, "posix_spawnp", _refuse("os.posix_spawnp"))
    # Each `os.spawn*` function calls `os.fork`, and each `os.exec*` function calls `os.execv` or `os.execve`.
    monkeypatch.setattr(os, "fork", _refuse("os.fork"))
    monkeypatch.setattr(os, "forkpty", _refuse("os.forkpty"))
    monkeypatch.setattr(os, "execv", _refuse("os.execv"))
    monkeypatch.setattr(os, "execve", _refuse("os.execve"))
    monkeypatch.setattr(socket.socket, "connect", _refuse("socket.socket.connect"))
    monkeypatch.setattr(socket.socket, "connect_ex", _refuse("socket.socket.connect_ex"))
    monkeypatch.setattr(socket.socket, "sendto", _refuse("socket.socket.sendto"))
    monkeypatch.setattr(socket.socket, "sendmsg", _refuse("socket.socket.sendmsg"))
    monkeypatch.setattr(socket, "getaddrinfo", _refuse("socket.getaddrinfo"))
    monkeypatch.setattr(socket, "gethostbyname", _refuse("socket.gethostbyname"))
    monkeypatch.setattr(socket, "gethostbyname_ex", _refuse("socket.gethostbyname_ex"))
    monkeypatch.setattr(socket, "gethostbyaddr", _refuse("socket.gethostbyaddr"))
    monkeypatch.setattr(socket, "getnameinfo", _refuse("socket.getnameinfo"))
    monkeypatch.setattr(socket, "create_connection", _refuse("socket.create_connection"))
    return home


class BrokenStdout(io.TextIOBase):
    """A stdout whose reader is gone. The first `write` or the first `flush` raises BrokenPipeError, as a pipe to `head` does."""

    def __init__(self, fails_on: str) -> None:
        super().__init__()
        self.fails_on = fails_on

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        if self.fails_on == "write":
            raise BrokenPipeError
        return len(text)

    def flush(self) -> None:
        if self.fails_on == "flush":
            raise BrokenPipeError

    def close(self) -> None:
        # The close of a garbage-collected stream calls flush, and a failure there would be an unraisable error.
        self.fails_on = ""
        super().close()


def closed_stringio() -> io.StringIO:
    stream = io.StringIO()
    stream.close()
    return stream


# One way to close stdout for each id: a broken pipe at the write, a broken pipe at the flush and a closed stream.
CLOSED_STDOUTS: dict[str, Callable[[], io.TextIOBase]] = {
    "BrokenPipeError": lambda: BrokenStdout("write"),
    "flush-BrokenPipeError": lambda: BrokenStdout("flush"),
    "closed-stream": closed_stringio,
}


class FakeLaunchctl:
    """A launchd that keeps the state of each label, like the real one.

    `print` of an unloaded label gives 113. A `bootout` answers at once, but the label stays for `lingering` more
    `print` calls (launchd lets go of a job late). A label in `stuck` never goes. A verb in `refuse` answers with a
    failure code, a label in `refuse_print_of` does so for `print` only, and a verb in `raises` raises its exception.
    """

    def __init__(self, states: dict[str, str] | None = None, *, lingering: int = 1) -> None:
        self.states: dict[str, str] = dict(states or {})
        self.lingering = lingering
        self.calls: list[list[str]] = []
        self.refuse: dict[str, tuple[int, str]] = {}
        self.refuse_print_of: dict[str, tuple[int, str]] = {}
        self.raises: dict[str, BaseException] = {}
        self.stuck: set[str] = set()
        self._leaving: dict[str, int] = {}

    def verbs(self) -> list[str]:
        return [call[0] for call in self.calls]

    def __call__(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        verb = args[0]
        if verb in self.raises:
            raise self.raises[verb]
        if verb in self.refuse:
            code, text = self.refuse[verb]
            return subprocess.CompletedProcess(list(args), code, "", text)
        return getattr(self, f"_{verb}")(list(args))

    def _answer(self, args: list[str], code: int = 0, out: str = "", err: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, code, out, err)

    def _described(self, args: list[str], state: str) -> subprocess.CompletedProcess[str]:
        """The text of `launchctl print` for one agent, as macOS 27.0.1 gives it: the target, a block, a state line."""
        return self._answer(args, out=f"{args[1]} = {{\n\tstate = {state}\n}}\n")

    def _print(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        label = args[1].rsplit("/", 1)[1]
        if label in self.refuse_print_of:
            code, text = self.refuse_print_of[label]
            return self._answer(args, code, err=text)
        if label in self._leaving:
            if label not in self.stuck:
                self._leaving[label] -= 1
            if self._leaving[label] >= 0:
                return self._described(args, "not running")
            del self._leaving[label]
        if label not in self.states:
            return self._answer(args, sched.LAUNCHD_NO_SERVICE, err="Could not find service in domain")
        return self._described(args, "running" if self.states[label] == "running" else "not running")

    def _bootout(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        label = args[1].rsplit("/", 1)[1]
        if self.states.pop(label, None) is not None:
            self._leaving[label] = self.lingering
        return self._answer(args)

    def _bootstrap(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        with Path(args[2]).open("rb") as handle:
            self.states[plistlib.load(handle)["Label"]] = "idle"
        return self._answer(args)


class World:
    """One Mac for a test: a repo with the project Python, an agents folder, a fake launchd, a clock and the schedule."""

    def __init__(self, tmp_path: Path, races: Sequence[Race] = (), now: datetime = NOW) -> None:
        self.repo = tmp_path / "repo"
        (self.repo / ".venv" / "bin").mkdir(parents=True)
        (self.repo / ".venv" / "bin" / "python").write_text("", encoding="utf-8")
        (self.repo / ".venv" / "bin" / "python").chmod(0o755)
        (self.repo / "scripts").mkdir()
        (self.repo / "scripts" / "record_feed.py").write_text("", encoding="utf-8")
        (self.repo / "scripts" / "schedule_feed_recorder.py").write_text("", encoding="utf-8")
        self.agents = tmp_path / "LaunchAgents"
        self.launchctl = FakeLaunchctl()
        self.races = list(races)
        self.now = now
        self.fetched: list[int] = []
        self.sleeps: list[float] = []
        # Two knobs for the clock tests: `wall_offset_s` moves the wall clock alone, and `slept_s` moves the run clock alone.
        self.wall_offset_s = 0.0
        self.slept_s = 0.0

    def host(self) -> sched.Host:
        return sched.Host(repo=self.repo, agents_dir=self.agents, uid=UID)

    def fetch(self, year: int) -> list[Race]:
        self.fetched.append(year)
        return [race for race in self.races if race.season == year]

    def env(self, host: sched.Host | None = None) -> sched.Env:
        return sched.Env(
            host=host or self.host(),
            clock=lambda: self.now + timedelta(seconds=self.wall_offset_s),
            run_clock=lambda: self.now.timestamp() + self.slept_s,
            launchctl=self.launchctl,
            fetch=self.fetch,
            sleep=self.sleeps.append,
            tz=TZ,
        )

    def main(self, *argv: str) -> int:
        return sched.main(list(argv), self.env())

    def refresh(self, *argv: str) -> int:
        return refresh_script.main(list(argv), self.env())

    def plist_files(self) -> list[Path]:
        return sorted(self.agents.glob("*")) if self.agents.exists() else []
