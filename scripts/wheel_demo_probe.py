"""Run the packaged demo without a terminal and print one JSON line.

    python -I scripts/wheel_demo_probe.py [--db-path PATH]

The line holds three keys: `module` (the file that `import pitwall` loaded), `rows` (the rows of the
live timing table after the key `l`), and `db` (the cache file of the app). The wheel check runs this file
inside a new environment, so the line proves which package ran and that the recording is inside it.
A 503 transport keeps the season screens offline. The exit code is 0 when the run ended, and the
caller judges `rows`. Any Python error gives a traceback and a nonzero exit code.
"""

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence

import httpx
from textual.widgets import DataTable

import pitwall
from pitwall.app import PitwallApp
from pitwall.cli import parse_args
from pitwall.config import AppConfig

PROBE_SEASON = 2026
# Bound of the wait for the timing rows. One pause lets the event loop run once.
MAX_PAUSES = 200
TERMINAL_SIZE = (120, 40)


def _unavailable(request: httpx.Request) -> httpx.Response:
    return httpx.Response(503)


async def _no_wait(seconds: float) -> None:
    """Replace the replay clock: a pause of any length lets the event loop run once."""
    await asyncio.sleep(0)


def _config(db_path: str | None) -> AppConfig:
    """Build the config of `pitwall --demo`, so the probe also covers the flag and the packaged recording."""
    args = parse_args(["--demo"] if db_path is None else ["--demo", "--db-path", db_path])
    options = {} if args.db_path is None else {"db_path": args.db_path}
    return AppConfig(season=PROBE_SEASON, replay_dir=args.replay, replay_speed=args.replay_speed, **options)


async def count_rows(config: AppConfig) -> int:
    """Open the Live screen, wait at most MAX_PAUSES pauses for a row, and return the row count."""
    app = PitwallApp(config, transport=httpx.MockTransport(_unavailable), replay_sleep=_no_wait)
    async with app.run_test(size=TERMINAL_SIZE) as pilot:
        await pilot.press("l")
        table = app.screen.query_one("#live-table", DataTable)
        for _ in range(MAX_PAUSES):
            if table.row_count:
                break
            await pilot.pause()
        return table.row_count


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the packaged demo without a terminal and print one JSON line.")
    parser.add_argument("--db-path", metavar="PATH", default=None, help="Cache database file of the run.")
    args = parser.parse_args(argv)
    config = _config(args.db_path)
    rows = asyncio.run(count_rows(config))
    sys.stdout.write(json.dumps({"module": pitwall.__file__, "rows": rows, "db": config.db_path}) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
