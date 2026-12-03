import argparse
import os
import sqlite3
import sys
import textwrap
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pitwall.app import PitwallApp

from pitwall import __version__
from pitwall.cache.db import connect, default_db_path, init_schema
from pitwall.config import (
    DEFAULT_REFRESH_INTERVAL_S,
    DEFAULT_REPLAY_SPEED,
    MAX_REPLAY_SPEED,
    MIN_REFRESH_INTERVAL_S,
    MIN_REPLAY_SPEED,
    AppConfig,
    default_season,
)
from pitwall.demo import demo_dir
from pitwall.openf1.auth import CredentialsError, OpenF1Credentials, credentials_from_env

HELP_EPILOG = """examples:
  pitwall
  pitwall --demo
  pitwall --demo --replay-speed 10
  pitwall --replay DIR
  pitwall --live

keys:
  s schedule, n standings, r results, p profiles, l live, g game, v views, q quit
"""


# A path cannot hold a NUL character. The help text marks each space of the cache path with it, so the wrap keeps the path whole.
_PATH_SPACE_MARK = "\0"


class _HelpFormatter(argparse.RawDescriptionHelpFormatter):
    """Wrap option help at spaces only. A long path and a path with spaces stay in one piece."""

    def _split_lines(self, text: str, width: int) -> list[str]:
        lines = textwrap.wrap(" ".join(text.split()), width, break_long_words=False, break_on_hyphens=False)
        return [line.replace(_PATH_SPACE_MARK, " ") for line in lines]


def _add_mode_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--replay",
        metavar="DIR",
        type=str,
        default=None,
        help="Directory containing OpenF1 session replay fixtures.",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Play the recorded session that ships with Pitwall.",
    )
    parser.add_argument(
        "--replay-speed",
        metavar="X",
        type=float,
        default=None,
        help=f"Replay speed multiplier ({MIN_REPLAY_SPEED:g}x to {MAX_REPLAY_SPEED:g}x, default {DEFAULT_REPLAY_SPEED:g}x).",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Follow the current live session via OpenF1.",
    )


def _expand_home_mark(path: str) -> str:
    """Expand a leading ~ or ~/ and keep each other path byte for byte.

    A shell does not expand the mark in --db-path=~/x.db, so the program does it.
    """
    if path == "~" or path.startswith("~/"):
        return os.path.expanduser(path)
    return path


def _add_cache_option(parser: argparse.ArgumentParser) -> None:
    # argparse expands each percent sign in help text, so a percent sign in the path is doubled.
    shown_path = _one_line(default_db_path()).replace("%", "%%").replace(" ", _PATH_SPACE_MARK)
    parser.add_argument(
        "--db-path",
        metavar="PATH",
        type=_expand_home_mark,
        default=None,
        help=f"Cache database file (default: {shown_path}).",
    )


def build_parser() -> argparse.ArgumentParser:
    """Return the argument parser with every option added."""
    parser = argparse.ArgumentParser(
        prog="pitwall",
        description="Formula 1 terminal companion for season data, replay timing, live sessions, and strategy.",
        epilog=HELP_EPILOG,
        formatter_class=_HelpFormatter,
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"pitwall {__version__}",
    )
    parser.add_argument(
        "--refresh-interval",
        metavar="SECONDS",
        type=int,
        default=DEFAULT_REFRESH_INTERVAL_S,
        help=f"Refresh interval in seconds (minimum {MIN_REFRESH_INTERVAL_S}, default {DEFAULT_REFRESH_INTERVAL_S}).",
    )
    _add_mode_options(parser)
    _add_cache_option(parser)
    return parser


def _check_mode_conflicts(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.live and args.replay is not None:
        parser.error("cannot specify --live with --replay")

    if args.demo and args.replay is not None:
        parser.error("cannot specify --demo with --replay")

    if args.demo and args.live:
        parser.error("cannot specify --demo with --live")

    if args.demo:
        args.replay = str(demo_dir())


def _check_replay_options(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.replay is not None and not Path(args.replay).is_dir():
        parser.error(f"replay directory does not exist: {args.replay}")

    if args.replay_speed is not None and args.replay is None:
        parser.error("cannot specify --replay-speed without --replay")

    if args.replay_speed is None:
        args.replay_speed = DEFAULT_REPLAY_SPEED

    if args.replay_speed < MIN_REPLAY_SPEED or args.replay_speed > MAX_REPLAY_SPEED:
        parser.error(f"replay-speed must be between {MIN_REPLAY_SPEED} and {MAX_REPLAY_SPEED}")


def _validate(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Apply the checks across options in a fixed order. Each failure calls parser.error, which exits with 2."""
    # Invariant: Refresh interval must be at least 5 seconds.
    if args.refresh_interval < MIN_REFRESH_INTERVAL_S:
        parser.error(f"refresh-interval must be at least {MIN_REFRESH_INTERVAL_S}")

    if args.db_path == "":
        parser.error("db-path must not be empty")

    if args.db_path is not None and "\0" in args.db_path:
        parser.error("db-path must not hold a NUL character")

    _check_mode_conflicts(parser, args)
    _check_replay_options(parser, args)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments for the pitwall application.

    Raises:
        SystemExit: If version is requested or invalid arguments are passed.
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    _validate(parser, args)
    return args


def _cache_path(args: argparse.Namespace) -> str:
    return args.db_path if args.db_path is not None else default_db_path()


def _one_line(text: str) -> str:
    """Show a part of the start error line or of the help as it is, or in repr form when it holds a character that is not printable.

    Invariant: the error line stays one line, and no control character reaches the terminal.
    """
    return text if text.isprintable() else repr(text)


def _prepare_cache(db_path: str) -> None:
    """Open the cache file, make its tables, and close it again.

    Failure Mode: raises OSError or sqlite3.Error when the path cannot hold a database.
    """
    conn = connect(db_path)
    try:
        init_schema(conn)
    finally:
        conn.close()


def build_app(args: argparse.Namespace, credentials: OpenF1Credentials | None = None) -> "PitwallApp":
    """Construct and configure the PitwallApp instance.

    The app import is lazy so --version stays headless (SPEC-02 AC-1).
    """
    from pitwall.app import PitwallApp

    config = AppConfig(
        season=default_season(),
        refresh_interval_s=args.refresh_interval,
        db_path=_cache_path(args),
        replay_dir=args.replay,
        replay_speed=args.replay_speed,
        live=args.live,
    )
    return PitwallApp(config=config, openf1_credentials=credentials)


def main(argv: list[str] | None = None, *, environ: Mapping[str, str] | None = None) -> int:
    """Run the command line interface.

    The login comes from the environment only, and only with --live. This is the one
    place in the package that reads the process environment.
    """
    args = parse_args(argv)
    credentials = None
    if args.live:
        try:
            credentials = credentials_from_env(os.environ if environ is None else environ)
        except CredentialsError as exc:
            sys.stderr.write(f"pitwall: error: {exc}\n")
            return 2
    db_path = _cache_path(args)
    try:
        _prepare_cache(db_path)
    except (OSError, sqlite3.Error) as exc:
        reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
        sys.stderr.write(f"pitwall: error: cannot open the cache database {_one_line(db_path)}: {_one_line(reason)}\n")
        return 2
    app = build_app(args, credentials)
    app.run()
    # Textual sets return_code to a nonzero value when an error stops the app.
    return app.return_code or 0
