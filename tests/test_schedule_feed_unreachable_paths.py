"""`install` and `selftest` of both scheduler scripts with a path that the user cannot reach, with a fake launchd."""

import contextlib
import os
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from schedule_feed_fakes import (  # noqa: F401 - pytest finds the fixture by name
    World,
    at,
    locked_folder,
    make_race,
    no_real_world,
)

pytestmark = pytest.mark.usefixtures("no_real_world")

# How each script runs, and the label of the job that its `install` loads.
SCRIPTS = {
    "recorder": (World.main, "dev.pitwall.feed-recorder.2026-23-race"),
    "refresh": (World.refresh, "dev.pitwall.feed-refresh"),
}
NO_PYTHON = "no project Python at {path}, run `uv sync` in the checkout"
NO_SCHEDULER = "no scheduler at {path}, the checkout is incomplete"
# One case for each file of the checkout that a script looks for before it asks launchd.
CHECKOUT_FILES = {
    "recorder-python": ("recorder", ".venv/bin/python", NO_PYTHON),
    "refresh-python": ("refresh", ".venv/bin/python", NO_PYTHON),
    "refresh-scheduler": ("refresh", "scripts/schedule_feed_recorder.py", NO_SCHEDULER),
}


@contextlib.contextmanager
def out_of_reach(path: Path) -> Iterator[None]:
    """Put a locked empty folder in the place of the folder of the path, so a stat of the path fails with errno 13."""
    shutil.rmtree(path.parent)
    with locked_folder(path.parent):
        # The precondition: as the super user the stat gives "not found", and the test fails here.
        # `os.stat` and not `Path.exists`: from Python 3.14 on, `Path.exists` gives False for this path.
        with pytest.raises(PermissionError, match="Permission denied"):
            os.stat(path)
        yield


@pytest.mark.parametrize("script", SCRIPTS)
def test_a_second_install_names_a_log_folder_that_the_user_cannot_reach(tmp_path, capsys, script):
    run, label = SCRIPTS[script]
    world = World(tmp_path, [make_race(start=at(6, 13))])
    assert run(world, "install") == 0
    job_file = world.agents / f"{label}.plist"
    payload = job_file.read_bytes()
    capsys.readouterr()
    world.launchctl.calls.clear()
    log_dir = world.host().log_dir

    with out_of_reach(log_dir):
        code = run(world, "install")

    shown = capsys.readouterr()
    assert code == 1
    assert shown.out == ""
    assert shown.err == (
        f"schedule_feed_{script}: {label} cannot be stored: [Errno 13] Permission denied: '{log_dir}'\n"
    )
    # The loaded job stays as it was: launchd got one question and no order, and the file holds the same bytes.
    assert world.launchctl.verbs() == ["print"]
    assert job_file.read_bytes() == payload


@pytest.mark.parametrize("command", ["install", "selftest"])
@pytest.mark.parametrize(("script", "name", "text"), CHECKOUT_FILES.values(), ids=CHECKOUT_FILES)
def test_a_checkout_file_that_the_user_cannot_reach_counts_as_missing(tmp_path, capsys, script, name, text, command):
    run, _ = SCRIPTS[script]
    world = World(tmp_path, [make_race(start=at(6, 13))])
    path = world.repo / name

    with out_of_reach(path):
        code = run(world, command)

    shown = capsys.readouterr()
    assert code == 2
    assert shown.out == ""
    assert shown.err == f"schedule_feed_{script}: {text.format(path=path)}\n"
    assert world.launchctl.calls == []
    assert world.plist_files() == []
