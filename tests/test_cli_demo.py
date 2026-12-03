"""pitwall --demo plays the recording that ships inside the package."""

import asyncio

import httpx
import pytest
from textual.widgets import DataTable

from pitwall.app import PitwallApp
from pitwall.cli import parse_args
from pitwall.config import DEFAULT_REPLAY_SPEED, AppConfig
from pitwall.demo import demo_dir

# Bound of the wait for the timing rows. One pause lets the event loop run once.
MAX_PAUSES = 200
DRIVER_COUNT = 22


def _exit_line(argv, capsys):
    with pytest.raises(SystemExit) as exc_info:
        parse_args(argv)
    lines = capsys.readouterr().err.splitlines()
    return exc_info.value.code, lines[-1]


def test_demo_sets_the_replay_folder_to_the_packaged_recording():
    args = parse_args(["--demo"])

    assert args.replay == str(demo_dir())
    assert args.demo is True
    assert args.replay_speed == DEFAULT_REPLAY_SPEED


def test_demo_is_off_without_the_flag():
    assert parse_args([]).demo is False


def test_demo_accepts_replay_speed():
    assert parse_args(["--demo", "--replay-speed", "10"]).replay_speed == 10.0


def test_demo_with_replay_is_a_usage_error(tmp_path, capsys):
    argv = ["--demo", "--replay", str(tmp_path)]

    assert _exit_line(argv, capsys) == (2, "pitwall: error: cannot specify --demo with --replay")


def test_demo_with_live_is_a_usage_error(capsys):
    assert _exit_line(["--demo", "--live"], capsys) == (2, "pitwall: error: cannot specify --demo with --live")


def test_the_live_replay_error_comes_first(capsys):
    argv = ["--demo", "--replay", ".", "--live"]

    assert _exit_line(argv, capsys) == (2, "pitwall: error: cannot specify --live with --replay")


def test_replay_folder_works_as_before(tmp_path):
    args = parse_args(["--replay", str(tmp_path)])

    assert args.replay == str(tmp_path)
    assert args.demo is False


async def test_demo_plays_timing_rows_from_the_packaged_recording(tmp_path):
    args = parse_args(["--demo"])
    config = AppConfig(
        season=2026, replay_dir=args.replay, replay_speed=args.replay_speed, db_path=str(tmp_path / "cache.db")
    )

    async def no_wait(seconds: float) -> None:
        await asyncio.sleep(0)

    app = PitwallApp(config, transport=httpx.MockTransport(lambda request: httpx.Response(503)), replay_sleep=no_wait)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.press("l")
        table = app.screen.query_one("#live-table", DataTable)
        for _ in range(MAX_PAUSES):
            if table.row_count:
                break
            await pilot.pause()

        assert table.row_count == DRIVER_COUNT
