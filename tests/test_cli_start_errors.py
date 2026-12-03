"""Pitwall ends with one stderr line and exit code 2 when it cannot open the cache database."""

import os
import sqlite3
from pathlib import Path

import pytest
from textual.screen import Screen

from pitwall.app import PitwallApp
from pitwall.cli import main

REPO_ROOT = Path(__file__).resolve().parent.parent
PREFIX = "pitwall: error: cannot open the cache database"


@pytest.fixture
def runs(monkeypatch):
    """Count each run of the app. The count replaces the interactive terminal."""
    calls: list[object] = []

    def fake_run(self, *args, **kwargs):
        calls.append(self)

    monkeypatch.setattr("pitwall.app.PitwallApp.run", fake_run)
    return calls


def _assert_one_line_exit(code, capsys, runs, expected_line):
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert captured.err == f"{expected_line}\n"
    assert runs == []


def test_a_folder_as_the_cache_file_ends_with_one_line_and_exit_two(tmp_path, capsys, runs):
    code = main(["--db-path", str(tmp_path)])

    _assert_one_line_exit(code, capsys, runs, f"{PREFIX} {tmp_path}: unable to open database file")


def test_a_file_as_the_parent_ends_with_one_line_and_exit_two(tmp_path, capsys, runs):
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    path = blocker / "x.db"

    code = main(["--db-path", str(path)])

    _assert_one_line_exit(code, capsys, runs, f"{PREFIX} {path}: File exists")


def test_a_parent_folder_with_mode_0500_ends_with_one_line_and_exit_two(tmp_path, capsys, runs):
    assert os.geteuid() != 0, "a root user ignores mode bits, so this test cannot run as root"
    read_only = tmp_path / "read-only"
    read_only.mkdir()
    read_only.chmod(0o500)
    path = read_only / "sub" / "x.db"
    try:
        code = main(["--db-path", str(path)])
    finally:
        read_only.chmod(0o700)

    _assert_one_line_exit(code, capsys, runs, f"{PREFIX} {path}: Permission denied")


def test_a_file_that_is_not_a_database_ends_with_one_line_and_exit_two(tmp_path, capsys, runs):
    path = tmp_path / "plain.db"
    path.write_text("this is text, not a database\n" * 20)

    code = main(["--db-path", str(path)])

    _assert_one_line_exit(code, capsys, runs, f"{PREFIX} {path}: file is not a database")


def test_a_default_path_that_is_a_folder_ends_with_one_line_and_exit_two(tmp_path, monkeypatch, capsys, runs):
    cache_folder = tmp_path / "user-cache"
    default_path = cache_folder / "pitwall.db"
    default_path.mkdir(parents=True)
    monkeypatch.setattr("pitwall.cache.db.user_cache_dir", lambda *args, **kwargs: str(cache_folder))

    code = main([])

    _assert_one_line_exit(code, capsys, runs, f"{PREFIX} {default_path}: unable to open database file")


def test_a_good_path_runs_the_app_once_and_leaves_the_tables_in_the_file(tmp_path, capsys, runs):
    path = tmp_path / "sub" / "good.db"

    code = main(["--db-path", str(path)])

    assert code == 0
    assert len(runs) == 1
    assert capsys.readouterr().err == ""
    conn = sqlite3.connect(path)
    try:
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    finally:
        conn.close()
    assert {"races", "refresh_log"} <= names


class StoppedApp:
    """Stands in for the app: run() returns at once and the app reports its return code."""

    def __init__(self, return_code):
        self.return_code = return_code

    def run(self):
        return None


class BrokenScreen(Screen):
    """A screen that fails when it opens."""

    def on_mount(self):
        raise RuntimeError("the screen cannot start")  # noqa: TRY003 - made-up failure for the test


def fail_in_on_mount(app):
    raise RuntimeError("the app cannot start")  # noqa: TRY003 - made-up failure for the test


def fail_in_a_worker(app):
    async def broken_work():
        raise RuntimeError("the work stopped")  # noqa: TRY003 - made-up failure for the test

    app.run_worker(broken_work())


def fail_in_a_screen(app):
    app.push_screen(BrokenScreen())


@pytest.mark.parametrize("failure", [fail_in_on_mount, fail_in_a_worker, fail_in_a_screen])
def test_an_error_under_a_headless_run_gives_exit_code_1(tmp_path, monkeypatch, failure):
    real_run = PitwallApp.run
    monkeypatch.setattr("pitwall.app.PitwallApp.on_mount", failure)
    monkeypatch.setattr("pitwall.app.PitwallApp.run", lambda self: real_run(self, headless=True))

    code = main(["--db-path", str(tmp_path / "x.db")])

    assert code == 1


@pytest.mark.parametrize("return_code", [1, 3])
def test_main_returns_the_return_code_of_the_app_when_it_is_not_zero(tmp_path, monkeypatch, return_code):
    monkeypatch.setattr("pitwall.cli.build_app", lambda args, credentials=None: StoppedApp(return_code))

    assert main(["--db-path", str(tmp_path / "x.db")]) == return_code


@pytest.mark.parametrize("return_code", [0, None])
def test_main_returns_zero_after_a_normal_quit(tmp_path, monkeypatch, return_code):
    monkeypatch.setattr("pitwall.cli.build_app", lambda args, credentials=None: StoppedApp(return_code))

    assert main(["--db-path", str(tmp_path / "x.db")]) == 0


def test_getting_started_names_the_three_exit_codes():
    text = (REPO_ROOT / "www" / "getting-started.md").read_text(encoding="utf-8")

    for code in ("0", "1", "2"):
        assert f"exit code {code}" in text


def _assert_one_clean_line(code, capsys, runs):
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert captured.err.count("\n") == 1
    assert captured.err.endswith("\n")
    assert captured.err[:-1].isprintable()
    assert runs == []
    return captured.err


@pytest.mark.parametrize(
    "name",
    ["a\nb.db", "a\x1b[31mb.db", "a\rb.db", "a\tb.db"],
    ids=["line_break", "escape", "carriage_return", "tab"],
)
def test_the_error_line_escapes_a_control_character_in_the_path(tmp_path, capsys, runs, name):
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    path = str(blocker / name)

    code = main(["--db-path", path])

    line = _assert_one_clean_line(code, capsys, runs)
    assert line == f"{PREFIX} {path!r}: File exists\n"


def test_the_error_line_escapes_a_control_character_in_the_reason(tmp_path, monkeypatch, capsys, runs):
    def broken_connect(path):
        raise sqlite3.DatabaseError("malformed schema\nname\x1b[31m")  # noqa: TRY003 - made-up failure for the test

    monkeypatch.setattr("pitwall.cli.connect", broken_connect)
    path = str(tmp_path / "x.db")

    code = main(["--db-path", path])

    line = _assert_one_clean_line(code, capsys, runs)
    assert line == f"{PREFIX} {path}: {'malformed schema\nname\x1b[31m'!r}\n"


def test_a_nul_character_in_the_db_path_is_a_usage_error(tmp_path, capsys, runs):
    with pytest.raises(SystemExit) as exc_info:
        main(["--db-path", str(tmp_path / "a\0b.db")])

    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert captured.out == ""
    assert captured.err.splitlines()[-1] == "pitwall: error: db-path must not hold a NUL character"
    assert runs == []
