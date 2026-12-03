"""Behavior tests for the launchd scheduler of the live probe: the commands, on a fake Mac."""

import json
import plistlib
import subprocess
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import live_probe
import pytest
import schedule_live_probe as slp

from pitwall.openf1.models import Session

NEW_YORK = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 3, 4, 0, tzinfo=UTC)
PREFIX = "dev.pitwall.live-probe"
FP1_LABEL = f"{PREFIX}.11429"
RACE_LABEL = f"{PREFIX}.11436"
RUN_JOB = ("run-job", FP1_LABEL, "--not-after=2026-12-04T11:30:00+00:00", "--", "--run-now", "--tier=free")
# What `run-job` writes to stderr on a Mac with no OpenF1 login. A World has no login unless a test gives it one.
NO_LOGIN_NOTE = (
    "schedule_live_probe: the environment and the Keychain hold no OpenF1 login. The probe runs without a login."
)


def session(key: int, name: str, start: datetime, hours: float = 1.0, meeting: int = 1302) -> Session:
    return Session(
        session_key=key,
        meeting_key=meeting,
        session_name=name,
        date_start=start,
        date_end=start + timedelta(hours=hours),
    )


FP1 = session(11429, "Practice 1", datetime(2026, 12, 4, 9, 30, tzinfo=UTC))
RACE = session(11436, "Race", datetime(2026, 12, 6, 13, 0, tzinfo=UTC), hours=2.0)
LUSAIL_RACE = session(11428, "Race", datetime(2026, 11, 29, 16, 0, tzinfo=UTC), hours=2.0, meeting=1301)


class FakeLaunchctl:
    """Stands in for /bin/launchctl: records each call and tracks which labels launchd holds."""

    def __init__(
        self,
        loaded: Sequence[str] = (),
        failing: Sequence[str] = (),
        slow_unloads: int = 0,
        running: Sequence[str] = (),
        failing_bootout: Sequence[str] = (),
    ) -> None:
        self.calls: list[tuple[str, ...]] = []
        # A running job is also a loaded job.
        self.running = set(running)
        self.loaded = set(loaded) | self.running
        self.failing = set(failing)
        # Labels whose bootout fails while every other label unloads.
        self.failing_bootout = set(failing_bootout)
        # How many `print` calls still show a job after its bootout.
        self.slow_unloads = slow_unloads
        self.lingering: dict[str, int] = {}
        self.agents_dir: Path | None = None
        self.files_at_bootout: list[bool] = []

    def __call__(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(tuple(args))
        verb = args[0]
        if verb in self.failing:
            return subprocess.CompletedProcess(args, 5, "", f"{verb} failed: 5: Input/output error\n")
        label = Path(args[-1]).stem if verb == "bootstrap" else args[1].rsplit("/", 1)[1]
        if verb == "print":
            return self._print(args, label)
        if verb == "bootstrap":
            self.loaded.add(label)
        elif verb == "bootout":
            if label in self.failing_bootout:
                return subprocess.CompletedProcess(args, 5, "", "bootout failed: 5: Input/output error\n")
            self.loaded.discard(label)
            self.running.discard(label)
            self.lingering[label] = self.slow_unloads
            if self.agents_dir is not None:
                self.files_at_bootout.append((self.agents_dir / f"{label}.plist").exists())
        else:
            raise AssertionError(verb)
        return subprocess.CompletedProcess(args, 0, "", "")

    def _print(self, args: Sequence[str], label: str) -> subprocess.CompletedProcess[str]:
        if not self._holds(label):
            return subprocess.CompletedProcess(args, 113, "", "")
        state = "running" if label in self.running else "not running"
        return subprocess.CompletedProcess(args, 0, f"{label} = {{\n\tstate = {state}\n}}\n", "")

    def _holds(self, label: str) -> bool:
        if label in self.loaded:
            return True
        left = self.lingering.get(label, 0)
        self.lingering[label] = max(left - 1, 0)
        return left > 0


class World:
    """One fake Mac: the environment the scheduler gets, and what the scheduler did to it."""

    def __init__(self, root: Path, launchctl: FakeLaunchctl | None = None) -> None:
        self.now = NOW
        self.sessions: dict[int, list[Session]] = {2026: [LUSAIL_RACE, FP1, RACE]}
        self.fetch_error: Exception | None = None
        self.fetched: list[int] = []
        self.probe_calls: list[list[str]] = []
        self.probe_environs: list[dict[str, str]] = []
        self.probe_result: int | Exception = 0
        self.awake: list[str] = []
        self.naps: list[float] = []
        self.host = slp.Host(repo=root / "repo", agents_dir=root / "LaunchAgents", uid=501)
        self.host.python.parent.mkdir(parents=True)
        self.host.python.touch()
        self.host.script.parent.mkdir(parents=True)
        self.host.script.touch()
        self.launchctl = launchctl or FakeLaunchctl()
        self.launchctl.agents_dir = self.host.agents_dir
        self.env = slp.Env(
            host=self.host,
            clock=lambda: self.now,
            launchctl=self.launchctl,
            fetch=self._fetch,
            probe_main=self._probe,
            keep_awake=self._keep_awake,
            sleep=self.naps.append,
            tz=NEW_YORK,
        )

    def _fetch(self, year: int) -> list[Session]:
        self.fetched.append(year)
        if self.fetch_error is not None:
            raise self.fetch_error
        return self.sessions.get(year, [])

    def _probe(self, argv: Sequence[str], *, environ: Mapping[str, str]) -> int:
        self.probe_calls.append(list(argv))
        self.probe_environs.append(dict(environ))
        self.awake.append("probe")
        if isinstance(self.probe_result, Exception):
            raise self.probe_result
        return self.probe_result

    @contextmanager
    def _keep_awake(self) -> Iterator[None]:
        self.awake.append("hold")
        try:
            yield
        finally:
            self.awake.append("release")

    def run(self, *argv: str) -> int:
        return slp.main(list(argv), self.env)

    def plists(self) -> list[str]:
        return sorted(path.name for path in self.host.agents_dir.glob("*"))

    def plist(self, label: str) -> dict[str, Any]:
        with self.host.plist_path(label).open("rb") as handle:
            return plistlib.load(handle)


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def rows(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def verbs(launchctl: FakeLaunchctl) -> list[str]:
    return [call[0] for call in launchctl.calls]


def probe_args_of(program: Sequence[str]) -> list[str]:
    return list(program[list(program).index("--") + 1 :])


# --- install ------------------------------------------------------------------


def test_install_writes_and_loads_one_job_per_session(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    code = world.run("install")

    assert code == 0
    assert world.plists() == [f"{FP1_LABEL}.plist", f"{RACE_LABEL}.plist"]
    assert world.launchctl.loaded == {FP1_LABEL, RACE_LABEL}
    assert world.plist(FP1_LABEL) == slp.build_plist(slp.session_job(FP1, "free"), world.host, NEW_YORK)
    assert [(row["action"], row["label"], row["title"], row["fires_local"]) for row in rows(capsys)] == [
        ("installed", FP1_LABEL, "Practice 1", "2026-12-04T04:10-05:00"),
        ("installed", RACE_LABEL, "Race", "2026-12-06T07:40-05:00"),
    ]


def test_install_loads_each_job_into_the_user_domain(world: World) -> None:
    world.run("install")

    assert ("bootstrap", "gui/501", str(world.host.plist_path(FP1_LABEL))) in world.launchctl.calls


def test_install_replaces_a_job_that_is_already_loaded(tmp_path: Path) -> None:
    world = World(tmp_path, FakeLaunchctl(loaded=[FP1_LABEL]))
    world.sessions = {2026: [FP1]}

    world.run("install")

    assert verbs(world.launchctl) == ["print", "bootout", "print", "bootstrap"]
    assert world.launchctl.loaded == {FP1_LABEL}


def test_install_waits_until_launchd_lets_go_of_the_old_job(tmp_path: Path) -> None:
    world = World(tmp_path, FakeLaunchctl(loaded=[FP1_LABEL], slow_unloads=2))
    world.sessions = {2026: [FP1]}

    code = world.run("install")

    assert code == 0
    assert verbs(world.launchctl) == ["print", "bootout", "print", "print", "print", "bootstrap"]
    assert world.naps == [slp.UNLOAD_PAUSE_S, slp.UNLOAD_PAUSE_S]


def test_install_fails_when_the_old_job_never_unloads(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    world = World(tmp_path, FakeLaunchctl(loaded=[FP1_LABEL], slow_unloads=10_000))
    world.sessions = {2026: [FP1]}

    code = world.run("install")

    assert code == 1
    assert "still holds" in capsys.readouterr().err
    assert "bootstrap" not in verbs(world.launchctl)
    assert len(world.naps) == slp.UNLOAD_ATTEMPTS
    assert world.plists() == []


def test_install_dry_run_shows_the_jobs_and_changes_nothing(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    code = world.run("install", "--dry-run")

    assert code == 0
    assert [row["action"] for row in rows(capsys)] == ["would-install", "would-install"]
    assert world.plists() == []
    assert world.launchctl.calls == []
    assert not world.host.log_dir.exists()


def test_install_makes_the_log_directory_launchd_writes_to(world: World) -> None:
    world.run("install")

    assert world.host.log_dir.is_dir()


def test_install_reports_that_no_session_is_in_the_window(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.sessions = {2026: [LUSAIL_RACE]}

    code = world.run("install", "--days", "3")

    assert code == 3
    assert "no session starts in the next 3 days" in capsys.readouterr().err
    assert world.plists() == []


def test_install_reports_that_openf1_could_not_be_read(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.fetch_error = slp.FetchError("refused")

    code = world.run("install")

    assert code == 4
    assert "schedule_live_probe: refused" in capsys.readouterr().err
    assert world.plists() == []


def test_install_leaves_no_file_when_launchd_refuses_the_job(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world = World(tmp_path, FakeLaunchctl(failing=["bootstrap"]))

    code = world.run("install")

    assert code == 1
    assert "launchctl bootstrap gui/501" in capsys.readouterr().err
    assert world.plists() == []


def test_install_gives_the_tier_to_the_probe(world: World) -> None:
    world.run("install", "--tier", "sponsor")

    program = world.plist(FP1_LABEL)["ProgramArguments"]
    assert live_probe.parse_args(probe_args_of(program)).tier == "sponsor"


def test_install_refuses_more_jobs_than_the_limit(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    first = NOW + timedelta(hours=2)
    crowd = [session(100 + n, f"Test {n}", first + timedelta(hours=2 * n)) for n in range(slp.MAX_JOBS + 1)]
    world.sessions = {2026: crowd}

    code = world.run("install")

    assert code == 2
    assert f"the limit is {slp.MAX_JOBS} jobs" in capsys.readouterr().err
    assert world.plists() == []


def test_install_reads_one_season_inside_a_year(world: World) -> None:
    world.run("install")

    assert world.fetched == [2026]


def test_install_reads_both_seasons_when_the_window_crosses_new_year(world: World) -> None:
    world.now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)

    world.run("install")

    assert world.fetched == [2026, 2027]


def test_install_needs_the_virtual_environment(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.host.python.unlink()

    code = world.run("install")

    assert code == 2
    assert "uv sync" in capsys.readouterr().err
    assert world.plists() == []


# --- status -------------------------------------------------------------------


def test_status_lists_each_job_with_its_load_state_and_times(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.run("install")
    world.launchctl.loaded.discard(RACE_LABEL)
    capsys.readouterr()

    code = world.run("status")

    assert code == 0
    assert rows(capsys) == [
        {
            "label": FP1_LABEL,
            "title": "Practice 1",
            "loaded": True,
            "fires_local": "12-04 04:10",
            "expires": "2026-12-04T11:30:00+00:00",
            "runnable": True,
        },
        {
            "label": RACE_LABEL,
            "title": "Race",
            "loaded": False,
            "fires_local": "12-06 07:40",
            "expires": "2026-12-06T16:00:00+00:00",
            "runnable": True,
        },
    ]


def test_status_ignores_other_launch_agents(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.host.agents_dir.mkdir()
    (world.host.agents_dir / "com.example.other.plist").write_bytes(plistlib.dumps({"Label": "com.example.other"}))

    world.run("status")

    assert rows(capsys) == []
    assert world.launchctl.calls == []


def test_status_prints_nothing_when_no_job_is_installed(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    code = world.run("status")

    assert code == 0
    assert capsys.readouterr().out == ""


# --- uninstall ----------------------------------------------------------------


def test_uninstall_removes_every_live_probe_job(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.run("install")
    capsys.readouterr()

    code = world.run("uninstall")

    assert code == 0
    assert world.plists() == []
    assert world.launchctl.loaded == set()
    assert [(row["action"], row["label"]) for row in rows(capsys)] == [("removed", FP1_LABEL), ("removed", RACE_LABEL)]


def test_uninstall_leaves_other_launch_agents_alone(world: World) -> None:
    world.run("install")
    (world.host.agents_dir / "com.example.other.plist").write_bytes(plistlib.dumps({"Label": "com.example.other"}))

    world.run("uninstall")

    assert world.plists() == ["com.example.other.plist"]
    assert not [call for call in world.launchctl.calls if "com.example.other" in " ".join(call)]


def test_uninstall_of_one_label_keeps_the_other_jobs(world: World) -> None:
    world.run("install")

    world.run("uninstall", FP1_LABEL)

    assert world.plists() == [f"{RACE_LABEL}.plist"]
    assert world.launchctl.loaded == {RACE_LABEL}


@pytest.mark.parametrize("label", ["com.example.other", f"{PREFIX}.../../evil", f"{PREFIX}.", f"x{PREFIX}.1"])
def test_uninstall_rejects_a_label_that_is_not_a_live_probe_job(world: World, label: str) -> None:
    with pytest.raises(SystemExit) as stop:
        world.run("uninstall", label)

    assert stop.value.code == 2
    assert world.launchctl.calls == []


def test_uninstall_dry_run_shows_the_jobs_and_changes_nothing(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.run("install")
    capsys.readouterr()
    calls_before = list(world.launchctl.calls)

    world.run("uninstall", "--dry-run")

    assert [row["action"] for row in rows(capsys)] == ["would-remove", "would-remove"]
    assert len(world.plists()) == 2
    assert world.launchctl.calls == calls_before


def test_uninstall_unloads_a_job_whose_file_is_already_gone(tmp_path: Path) -> None:
    world = World(tmp_path, FakeLaunchctl(loaded=[FP1_LABEL]))

    world.run("uninstall", FP1_LABEL)

    assert world.launchctl.loaded == set()


# --- run-job: what launchd starts ---------------------------------------------


def test_run_job_runs_the_probe_with_its_arguments_and_returns_its_exit_code(world: World) -> None:
    world.probe_result = 4

    code = world.run(*RUN_JOB)

    assert code == 4
    assert world.probe_calls == [["--run-now", "--tier=free"]]


def test_run_job_holds_the_mac_awake_for_the_whole_probe(world: World) -> None:
    world.run(*RUN_JOB)

    assert world.awake == ["hold", "probe", "release"]


def test_run_job_removes_its_own_file_before_it_leaves_launchd(world: World) -> None:
    world.sessions = {2026: [FP1]}
    world.run("install")

    world.run(*RUN_JOB)

    assert world.plists() == []
    assert world.launchctl.loaded == set()
    assert world.launchctl.files_at_bootout == [False]


def test_run_job_removes_its_job_when_the_probe_crashes(world: World) -> None:
    world.sessions = {2026: [FP1]}
    world.run("install")
    world.probe_result = RuntimeError("boom")

    code = world.run(*RUN_JOB)

    assert code == 70
    assert world.plists() == []
    assert world.awake == ["hold", "probe", "release"]


def test_run_job_past_its_expiry_removes_the_job_and_skips_the_probe(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.sessions = {2026: [FP1]}
    world.run("install")
    world.now = datetime(2027, 12, 4, 9, 10, tzinfo=UTC)

    code = world.run(*RUN_JOB)

    assert code == 3
    assert world.probe_calls == []
    assert world.plists() == []
    assert "expired" in capsys.readouterr().err


def test_run_job_still_runs_the_probe_at_the_expiry_itself(world: World) -> None:
    world.now = datetime(2026, 12, 4, 11, 30, tzinfo=UTC)

    world.run(*RUN_JOB)

    assert len(world.probe_calls) == 1


def test_run_job_rejects_a_label_that_is_not_a_live_probe_job(world: World) -> None:
    with pytest.raises(SystemExit) as stop:
        world.run("run-job", "com.example.other", "--not-after=2026-12-04T11:30:00+00:00", "--", "--run-now")

    assert stop.value.code == 2
    assert world.probe_calls == []


def test_run_job_needs_an_expiry(world: World) -> None:
    with pytest.raises(SystemExit) as stop:
        world.run("run-job", FP1_LABEL, "--", "--run-now")

    assert stop.value.code == 2
    assert world.probe_calls == []


# --- selftest -----------------------------------------------------------------


def test_selftest_schedules_one_smoke_run_at_a_whole_minute_ahead(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.now = datetime(2026, 12, 3, 4, 0, 20, tzinfo=UTC)

    code = world.run("selftest")

    plist = world.plist(f"{PREFIX}.selftest")
    program = plist["ProgramArguments"]
    probe = live_probe.parse_args(probe_args_of(program))
    assert code == 0
    assert plist["StartCalendarInterval"] == {"Month": 12, "Day": 2, "Hour": 23, "Minute": 3}
    assert (probe.run_now, probe.max_duration) == (True, 90.0)
    assert "--not-after=2026-12-03T05:03:00+00:00" in program
    assert [(row["action"], row["label"]) for row in rows(capsys)] == [("installed", f"{PREFIX}.selftest")]


def test_selftest_can_start_later(world: World) -> None:
    world.run("selftest", "--in-minutes", "5")

    assert world.plist(f"{PREFIX}.selftest")["StartCalendarInterval"]["Minute"] == 5


# --- the command line ----------------------------------------------------------


def test_a_missing_command_is_a_usage_error(world: World) -> None:
    with pytest.raises(SystemExit) as stop:
        world.run()

    assert stop.value.code == 2
