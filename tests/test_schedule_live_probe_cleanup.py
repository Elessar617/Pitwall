"""Behavior tests for failures around the probe run: cleanup, launchd read errors, and caffeinate."""

import dataclasses
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
import schedule_live_probe as slp
from test_schedule_live_probe import (
    FP1,
    FP1_LABEL,
    NO_LOGIN_NOTE,
    RACE_LABEL,
    RUN_JOB,
    FakeLaunchctl,
    World,
)


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def failing_print_world(tmp_path: Path) -> World:
    return World(tmp_path, FakeLaunchctl(loaded=[FP1_LABEL], failing=["print"]))


# --- S1: a cleanup failure never replaces what the run-job body did -----------------


@pytest.mark.parametrize("probe_code", [0, 4])
def test_run_job_keeps_the_probe_exit_code_when_the_cleanup_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], probe_code: int
) -> None:
    world = World(tmp_path, FakeLaunchctl(loaded=[FP1_LABEL], failing_bootout=[FP1_LABEL]))
    world.probe_result = probe_code

    code = world.run(*RUN_JOB)

    err = capsys.readouterr().err.splitlines()
    assert code == probe_code
    # The fake Mac holds no login, so the note about that comes first. The cleanup adds one line.
    assert err[:-1] == [NO_LOGIN_NOTE]
    assert FP1_LABEL in err[-1]
    assert "launchctl bootout" in err[-1]


def test_run_job_keeps_the_probe_exit_code_when_the_cleanup_cannot_delete_the_file(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(env: slp.Env, label: str) -> None:
        raise PermissionError("denied")

    monkeypatch.setattr(slp, "remove_job", broken)
    world.probe_result = 4

    code = world.run(*RUN_JOB)

    err = capsys.readouterr().err.splitlines()
    assert code == 4
    # The fake Mac holds no login, so the note about that comes first. The cleanup adds one line.
    assert err[:-1] == [NO_LOGIN_NOTE]
    assert FP1_LABEL in err[-1]
    assert "denied" in err[-1]


def test_run_job_keeps_the_crash_of_the_probe_when_the_cleanup_fails_too(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world = World(tmp_path, FakeLaunchctl(loaded=[FP1_LABEL], failing_bootout=[FP1_LABEL]))
    world.probe_result = RuntimeError("probe boom")

    code = world.run(*RUN_JOB)

    err = capsys.readouterr().err
    assert code == 70
    assert "probe boom" in err
    assert "launchctl bootout" in err


# --- S2: only launchd's own "no such service" code means absent ---------------------


def test_launchd_state_reads_code_113_as_absent(world: World) -> None:
    assert slp.LAUNCHD_NO_SERVICE == 113
    assert slp._launchd_state(world.env, FP1_LABEL) == "absent"


def test_launchd_state_raises_for_any_other_failure_and_names_job_code_and_text(tmp_path: Path) -> None:
    world = failing_print_world(tmp_path)

    with pytest.raises(slp.LaunchdError) as caught:
        slp._launchd_state(world.env, FP1_LABEL)

    text = str(caught.value)
    assert FP1_LABEL in text
    assert "5" in text
    assert "Input/output error" in text


def test_install_stops_with_exit_code_1_when_launchd_state_cannot_be_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world = World(tmp_path, FakeLaunchctl(failing=["print"]))

    code = world.run("install")

    err = capsys.readouterr().err
    assert code == 1
    assert FP1_LABEL in err or RACE_LABEL in err
    assert "Input/output error" in err
    assert "Traceback" not in err
    assert world.plists() == []
    assert "bootout" not in [call[0] for call in world.launchctl.calls]


def test_uninstall_keeps_the_file_and_exits_with_1_when_launchd_state_cannot_be_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world = World(tmp_path)
    world.sessions = {2026: [FP1]}
    world.run("install")
    world.launchctl.failing = {"print"}
    capsys.readouterr()

    code = world.run("uninstall", FP1_LABEL)

    err = capsys.readouterr().err
    assert code == 1
    assert FP1_LABEL in err
    assert "Traceback" not in err
    assert world.plists() == [f"{FP1_LABEL}.plist"]


def test_status_marks_a_job_whose_launchd_state_cannot_be_read_and_lists_the_others(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.run("install")
    capsys.readouterr()
    world.launchctl.failing = {"print"}

    code = world.run("status")

    out = capsys.readouterr()
    listed = [json.loads(line) for line in out.out.splitlines()]
    assert code == 1
    assert [row["label"] for row in listed] == [FP1_LABEL, RACE_LABEL]
    assert all("error" in row and "loaded" not in row for row in listed)
    assert "Traceback" not in out.err


def test_run_job_keeps_the_probe_exit_code_when_launchd_state_cannot_be_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world = failing_print_world(tmp_path)
    world.probe_result = 4

    code = world.run(*RUN_JOB)

    assert code == 4
    assert "Input/output error" in capsys.readouterr().err


# --- S3: a caffeinate start failure runs the block without the hold -----------------


def refusing_popen(argv: Sequence[str], **options: Any) -> Any:
    raise FileNotFoundError("no caffeinate here")  # noqa: TRY003 - test double, the text is asserted


def test_caffeinate_runs_the_block_without_the_hold_when_the_start_fails(
    capsys: pytest.CaptureFixture[str],
) -> None:
    ran: list[str] = []

    with slp.caffeinate(refusing_popen):
        ran.append("inside")

    err = capsys.readouterr().err.splitlines()
    assert ran == ["inside"]
    assert len(err) == 1
    assert "caffeinate" in err[0]
    assert "no caffeinate here" in err[0]


def test_caffeinate_still_raises_what_the_block_raises_when_the_start_failed() -> None:
    with pytest.raises(RuntimeError, match="inside"), slp.caffeinate(refusing_popen):
        raise RuntimeError("inside")


def test_run_job_still_runs_the_probe_when_caffeinate_cannot_start(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.env = dataclasses.replace(world.env, keep_awake=lambda: slp.caffeinate(refusing_popen))
    world.probe_result = 4

    code = world.run(*RUN_JOB)

    assert code == 4
    assert world.probe_calls == [["--run-now", "--tier=free"]]
    assert "caffeinate" in capsys.readouterr().err
