"""The cache database lives in the user cache folder, and --db-path sets another file."""

import httpx
import pytest

from pitwall.app import PitwallApp
from pitwall.cache.db import connect, default_db_path
from pitwall.cli import build_app, parse_args
from pitwall.config import AppConfig


class CacheDirSpy:
    """A stand-in for platformdirs.user_cache_dir that records each call and returns a fixed folder."""

    def __init__(self, folder):
        self.folder = folder
        self.calls = []

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return str(self.folder)


@pytest.fixture
def cache_spy(tmp_path, monkeypatch):
    spy = CacheDirSpy(tmp_path / "user-cache" / "pitwall")
    monkeypatch.setattr("pitwall.cache.db.user_cache_dir", spy)
    return spy


def _error_line(capsys):
    return capsys.readouterr().err.splitlines()[-1]


def test_default_db_path_is_pitwall_db_in_the_user_cache_folder(cache_spy):
    assert default_db_path() == str(cache_spy.folder / "pitwall.db")
    assert cache_spy.calls == [(("pitwall",), {})]


def test_default_db_path_makes_no_folder(cache_spy):
    default_db_path()

    assert not cache_spy.folder.exists()


def test_app_config_default_db_path_is_the_cache_path(cache_spy):
    assert AppConfig(season=2026).db_path == default_db_path()


def test_app_config_keeps_an_explicit_db_path():
    assert AppConfig(season=2026, live=True, db_path="x/y.db").db_path == "x/y.db"


def test_connect_without_argument_uses_the_default_path(cache_spy):
    conn = connect()
    conn.close()

    assert (cache_spy.folder / "pitwall.db").is_file()


async def test_a_run_from_an_empty_folder_creates_nothing_there(cache_spy, tmp_path, monkeypatch):
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.chdir(empty)
    app = PitwallApp(AppConfig(season=2026), transport=httpx.MockTransport(lambda request: httpx.Response(503)))

    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()

    assert list(empty.iterdir()) == []
    assert (cache_spy.folder / "pitwall.db").is_file()


@pytest.mark.parametrize("argv", [["--version"], ["--help"], ["--demo", "--live"]], ids=["version", "help", "usage"])
def test_version_and_help_and_usage_errors_make_no_cache_folder(cache_spy, argv):
    with pytest.raises(SystemExit):
        parse_args(argv)

    assert not cache_spy.folder.exists()


def test_db_path_option_sets_the_path(cache_spy):
    args = parse_args(["--db-path", "a/b.db"])

    assert args.db_path == "a/b.db"
    assert build_app(args).config.db_path == "a/b.db"


def test_without_db_path_the_default_cache_path_is_used(cache_spy):
    args = parse_args([])

    assert args.db_path is None
    assert build_app(args).config.db_path == default_db_path()


def test_db_path_empty_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as exc_info:
        parse_args(["--db-path", ""])

    assert exc_info.value.code == 2
    assert _error_line(capsys) == "pitwall: error: db-path must not be empty"


def test_help_names_the_default_cache_folder(cache_spy, capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "500")

    with pytest.raises(SystemExit):
        parse_args(["--help"])

    text = " ".join(capsys.readouterr().out.split())
    assert f"Cache database file (default: {default_db_path()})." in text


def test_help_survives_a_percent_sign_in_the_cache_path(tmp_path, monkeypatch, capsys):
    spy = CacheDirSpy(tmp_path / "100%-cache")
    monkeypatch.setattr("pitwall.cache.db.user_cache_dir", spy)
    monkeypatch.setenv("COLUMNS", "500")

    with pytest.raises(SystemExit) as exc_info:
        parse_args(["--help"])

    assert exc_info.value.code == 0
    assert "100%-cache" in capsys.readouterr().out


def test_help_at_80_columns_holds_the_default_cache_path_in_one_piece(monkeypatch, capsys):
    folder = "/home/someone/.cache/a-long-folder-name-for-the-user-cache/pitwall"
    monkeypatch.setattr("pitwall.cache.db.user_cache_dir", lambda *args, **kwargs: folder)
    monkeypatch.setenv("COLUMNS", "80")
    path = default_db_path()
    assert len(path) >= 60

    with pytest.raises(SystemExit):
        parse_args(["--help"])

    lines = capsys.readouterr().out.splitlines()
    assert any(path in line for line in lines)


UNPRINTABLE = {"tab": "\t", "no_break_space": "\u00a0", "escape": "\x1b", "line_break": "\n"}


@pytest.mark.parametrize("char", list(UNPRINTABLE.values()), ids=list(UNPRINTABLE))
def test_help_escapes_a_default_cache_path_that_is_not_printable(monkeypatch, capsys, char):
    folder = f"/home/someone/.cache/a-long-folder{char}name-for-the-user-cache/pitwall"
    monkeypatch.setattr("pitwall.cache.db.user_cache_dir", lambda *args, **kwargs: folder)
    path = default_db_path()
    assert not path.isprintable()

    with pytest.raises(SystemExit):
        parse_args(["--help"])

    out = capsys.readouterr().out
    assert any(repr(path) in line for line in out.split("\n"))
    assert all(line.isprintable() for line in out.split("\n"))


@pytest.mark.parametrize(
    ("argv", "name"),
    [(["--db-path=~/x.db"], "x.db"), (["--db-path", "~/x.db"], "x.db"), (["--db-path", "~"], "")],
    ids=["equals", "separate", "bare"],
)
def test_db_path_expands_a_leading_home_mark(tmp_path, monkeypatch, argv, name):
    monkeypatch.setenv("HOME", str(tmp_path))

    args = parse_args(argv)

    assert args.db_path == str(tmp_path / name)


@pytest.mark.parametrize("path", ["a/b.db", "/home/someone/x.db", "a/~/b.db", "x~.db", "~x.db"])
def test_db_path_keeps_each_path_that_does_not_start_with_a_home_mark(tmp_path, monkeypatch, path):
    monkeypatch.setenv("HOME", str(tmp_path))

    assert parse_args(["--db-path", path]).db_path == path


@pytest.mark.parametrize(
    "folder",
    [
        "/home/someone/.cache/folder with one space in its name/pitwall",
        "/home/someone/.cache/folder with  two spaces in its name/pitwall",
    ],
    ids=["one_space", "two_spaces"],
)
def test_help_at_80_columns_holds_a_default_cache_path_with_spaces_in_one_piece(folder, monkeypatch, capsys):
    monkeypatch.setattr("pitwall.cache.db.user_cache_dir", lambda *args, **kwargs: folder)
    monkeypatch.setenv("COLUMNS", "80")
    path = default_db_path()
    assert len(path) >= 60

    with pytest.raises(SystemExit):
        parse_args(["--help"])

    lines = capsys.readouterr().out.splitlines()
    assert any(path in line for line in lines)
