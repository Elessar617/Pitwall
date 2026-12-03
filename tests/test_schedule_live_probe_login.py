"""Behavior tests for the stored OpenF1 login of a scheduled probe run."""

import dataclasses
import os
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path
from types import MappingProxyType

import live_probe
import live_probe_keychain as kc
import pytest
import schedule_live_probe as slp
from test_schedule_live_probe import FP1_LABEL, NO_LOGIN_NOTE, NOW, RUN_JOB, FakeLaunchctl, World

LOGIN = {"OPENF1_USERNAME": "user@example.test", "OPENF1_PASSWORD": "pw-SECRET-1"}
SHELL = {"HOME": "/Users/someone", "PATH": "/usr/bin:/bin"}


class LoginWorld(World):
    """A fake Mac with a Keychain: records when the login is read. Its own variables cannot change."""

    def __init__(
        self, root: Path, stored: dict[str, str] | Exception | None = None, environ: Mapping[str, str] = SHELL
    ) -> None:
        super().__init__(root, FakeLaunchctl(loaded=[FP1_LABEL]))
        self.stored = LOGIN if stored is None else stored
        # A read-only mapping: a scheduler that puts the login into its own environment crashes.
        self.environ = MappingProxyType(dict(environ))
        self.env = dataclasses.replace(self.env, read_login=self._read_login, environ=self.environ)

    def _read_login(self) -> dict[str, str]:
        self.awake.append("read")
        if isinstance(self.stored, Exception):
            raise self.stored
        return dict(self.stored)


def test_run_job_gives_the_stored_login_to_the_probe_with_its_other_variables(tmp_path: Path) -> None:
    world = LoginWorld(tmp_path)

    world.run(*RUN_JOB)

    assert world.probe_environs == [{**SHELL, **LOGIN}]


def test_run_job_reads_the_login_while_the_mac_is_held_awake(tmp_path: Path) -> None:
    world = LoginWorld(tmp_path)

    world.run(*RUN_JOB)

    assert world.awake == ["hold", "read", "probe", "release"]


def test_run_job_never_puts_the_login_into_its_own_variables(tmp_path: Path) -> None:
    world = LoginWorld(tmp_path)

    code = world.run(*RUN_JOB)

    assert code == 0
    assert dict(world.environ) == SHELL


def test_run_job_past_its_expiry_does_not_read_the_keychain(tmp_path: Path) -> None:
    world = LoginWorld(tmp_path)
    world.now = NOW + timedelta(days=30)

    code = world.run(*RUN_JOB)

    assert code == 3
    assert world.awake == []
    assert world.probe_environs == []


@pytest.mark.parametrize("name", sorted(LOGIN))
def test_run_job_does_not_read_the_keychain_when_its_variables_hold_a_login_value(tmp_path: Path, name: str) -> None:
    shell = {**SHELL, name: "from-the-shell"}
    world = LoginWorld(tmp_path, environ=shell)

    world.run(*RUN_JOB)

    assert world.awake == ["hold", "probe", "release"]
    assert world.probe_environs == [shell]


def test_run_job_reads_the_keychain_when_a_login_variable_is_set_but_empty(tmp_path: Path) -> None:
    world = LoginWorld(tmp_path, environ={**SHELL, "OPENF1_USERNAME": ""})

    world.run(*RUN_JOB)

    assert world.probe_environs == [{**SHELL, **LOGIN}]


def test_run_job_runs_the_probe_without_a_login_when_the_keychain_cannot_be_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world = LoginWorld(tmp_path, stored=kc.KeychainError("security exited with code 36 for the account username"))
    world.probe_result = 4

    code = world.run(*RUN_JOB)

    assert code == 4
    assert world.probe_environs == [SHELL]
    assert capsys.readouterr().err.splitlines() == [
        "schedule_live_probe: cannot read the OpenF1 login from the Keychain: "
        "security exited with code 36 for the account username. The probe runs without a login."
    ]


def test_run_job_without_a_login_runs_the_probe_and_says_that_it_has_no_login(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world = LoginWorld(tmp_path, stored={})

    code = world.run(*RUN_JOB)

    assert code == 0
    assert world.probe_environs == [SHELL]
    assert capsys.readouterr().err.splitlines() == [NO_LOGIN_NOTE]


def test_run_job_with_a_login_says_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    world = LoginWorld(tmp_path)

    world.run(*RUN_JOB)

    assert capsys.readouterr().err == ""


def test_run_job_does_not_put_the_login_into_the_variables_of_the_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An empty value counts as not set. monkeypatch removes both names after the test.
    empty = dict.fromkeys(LOGIN, "")
    for name in empty:
        monkeypatch.setenv(name, "")
    world = LoginWorld(tmp_path)
    world.env = dataclasses.replace(world.env, environ=os.environ)

    world.run(*RUN_JOB)

    assert {name: world.probe_environs[0][name] for name in LOGIN} == LOGIN
    assert {name: os.environ[name] for name in LOGIN} == empty


def test_run_job_gives_the_variables_to_the_real_probe_which_refuses_half_a_login(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world = LoginWorld(tmp_path, environ={**SHELL, "OPENF1_USERNAME": "user@example.test"})
    world.env = dataclasses.replace(world.env, probe_main=live_probe.main)

    code = world.run(*RUN_JOB)

    assert code == 2
    assert capsys.readouterr().err.splitlines() == [
        "live_probe: OPENF1_PASSWORD is not set, but OPENF1_USERNAME is set. Set both or neither."
    ]


def test_an_env_without_the_two_login_fields_reads_no_keychain_and_no_variables_of_the_process(tmp_path: Path) -> None:
    env = World(tmp_path).env

    assert env.read_login() == {}
    assert env.environ == {}
    assert env.environ is not os.environ


def test_the_real_environment_reads_the_keychain_and_the_variables_of_the_process() -> None:
    env = slp.real_env()

    assert env.read_login is kc.stored_login
    assert env.environ is os.environ
    assert env.probe_main is live_probe.main
