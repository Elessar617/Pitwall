import os

import pytest
from mode_locker import Locker

import pitwall
from pitwall.cli import build_app, build_parser, main, parse_args
from pitwall.config import DEFAULT_REPLAY_SPEED


def test_version_prints_and_exits_zero(capsys):
    with pytest.raises(SystemExit) as exc_info:
        main(["--version"])

    captured = capsys.readouterr()
    assert exc_info.value.code == 0
    assert captured.out.strip() == f"pitwall {pitwall.__version__}"


def test_version_does_not_build_app(monkeypatch):
    def mock_build_app(args):
        raise AssertionError("build_app should not be called")  # noqa: TRY003 - the message names the call the test forbids

    monkeypatch.setattr("pitwall.cli.build_app", mock_build_app)

    with pytest.raises(SystemExit):
        main(["--version"])


def test_build_app_plumbs_config(monkeypatch, tmp_path):
    # cli binds default_season at import; patch the cli-bound name, not the origin.
    monkeypatch.setattr("pitwall.cli.default_season", lambda now=None: 2026)
    db_path = str(tmp_path / "plumbed.db")
    args = parse_args(["--db-path", db_path])

    app = build_app(args)

    assert app.config.db_path == db_path
    assert app.config.season == 2026


# Each option by its name in the namespace: a command line without the option, and the words that add it.
OPTION_CASES = {
    "replay": ([], ["--replay", "."]),
    "demo": ([], ["--demo"]),
    "replay_speed": (["--demo"], ["--replay-speed", "10"]),
    "live": ([], ["--live"]),
    "db_path": ([], ["--db-path", "other.db"]),
}


def test_each_option_has_a_case():
    # A namespace holds each name one time, also when two options share it. So this test counts the options themselves.
    options = [action.dest for action in build_parser()._actions if action.dest not in ("help", "version")]

    assert options == list(OPTION_CASES)


@pytest.mark.parametrize("option", OPTION_CASES)
def test_each_option_changes_a_setting_of_the_app(option):
    # An option that changes no setting has no effect. tests/test_config.py checks that the app reads each setting.
    without, added = OPTION_CASES[option]

    assert build_app(parse_args([*without, *added])).config != build_app(parse_args(without)).config


def test_main_runs_app_once(monkeypatch):
    run_calls = 0

    def mock_run(self):
        nonlocal run_calls
        run_calls += 1
        return 0

    # The interactive-terminal boundary is the one permitted mock here (SPEC AC-5).
    monkeypatch.setattr("pitwall.app.PitwallApp.run", mock_run)

    exit_code = main([])

    assert exit_code == 0
    assert run_calls == 1


@pytest.mark.parametrize("name", ["DEFAULT_REPLAY_SPEED", "MIN_REPLAY_SPEED", "MAX_REPLAY_SPEED"])
def test_cli_takes_the_replay_speeds_from_the_config_module(name):
    import pitwall.cli as cli_module
    import pitwall.config as config_module

    # A second definition of the same number is another float object, so `is` finds it.
    assert getattr(cli_module, name) is getattr(config_module, name)


def test_cli_help_highlights_modes_examples_and_defaults(capsys):
    with pytest.raises(SystemExit) as exc_info:
        parse_args(["--help"])

    captured = capsys.readouterr()
    assert exc_info.value.code == 0
    assert "Formula 1 terminal companion" in captured.out
    assert "examples:" in captured.out
    assert "pitwall --demo" in captured.out
    assert "fixtures/openf1" not in captured.out
    assert "pitwall --live" in captured.out
    assert "refresh" not in captured.out.lower()
    assert f"default {DEFAULT_REPLAY_SPEED:g}x" in captured.out


def test_replay_flags_happy_path(tmp_path):
    # default values
    args = parse_args([])
    assert args.replay is None
    assert args.replay_speed == DEFAULT_REPLAY_SPEED

    # valid --replay
    tmpdir = tmp_path / "replay_fixtures"
    tmpdir.mkdir()
    args = parse_args(["--replay", str(tmpdir)])
    assert args.replay == str(tmpdir)
    assert args.replay_speed == DEFAULT_REPLAY_SPEED

    # valid --replay and --replay-speed
    args = parse_args(["--replay", str(tmpdir), "--replay-speed", "120.0"])
    assert args.replay == str(tmpdir)
    assert args.replay_speed == 120.0


def test_replay_flags_nonexistent_dir(capsys):
    with pytest.raises(SystemExit) as exc_info:
        parse_args(["--replay", "nonexistent_directory_12345"])
    assert exc_info.value.code == 2
    captured = capsys.readouterr()
    assert "nonexistent_directory_12345" in captured.err


@pytest.fixture
def locker():
    assert os.geteuid() != 0, "a root user ignores mode bits, so a test with a locked folder cannot run as root"
    changer = Locker()
    yield changer
    changer.restore()


def _assert_no_replay_folder(replay, capsys):
    with pytest.raises(SystemExit) as exc_info:
        parse_args(["--replay", str(replay)])

    assert exc_info.value.code == 2
    assert capsys.readouterr().err.splitlines()[-1] == f"pitwall: error: replay directory does not exist: {replay}"


def test_replay_refuses_a_folder_in_a_folder_that_the_user_cannot_enter(capsys, tmp_path, locker):
    replay = tmp_path / "locked" / "replay"
    replay.mkdir(parents=True)
    locker.lock(replay.parent, 0o000)

    _assert_no_replay_folder(replay, capsys)


def test_replay_refuses_a_folder_name_above_the_name_limit(capsys, tmp_path):
    # The limit is 255 bytes for one name, so the stat of this folder fails, and not with "not found".
    _assert_no_replay_folder(tmp_path / ("a" * 300), capsys)


def test_replay_refuses_a_file(capsys, tmp_path):
    replay = tmp_path / "recording.txt"
    replay.write_text("")

    _assert_no_replay_folder(replay, capsys)


def test_replay_speed_out_of_bounds(capsys, tmp_path):
    tmpdir = tmp_path / "replay_fixtures"
    tmpdir.mkdir()
    # speed too low
    with pytest.raises(SystemExit) as exc_info:
        parse_args(["--replay", str(tmpdir), "--replay-speed", "0.5"])
    assert exc_info.value.code == 2
    captured = capsys.readouterr()
    assert "0.5" in captured.err or "speed" in captured.err.lower()

    # speed too high
    with pytest.raises(SystemExit) as exc_info:
        parse_args(["--replay", str(tmpdir), "--replay-speed", "700"])
    assert exc_info.value.code == 2
    captured = capsys.readouterr()
    assert "700" in captured.err or "speed" in captured.err.lower()


def test_replay_speed_without_replay(capsys):
    with pytest.raises(SystemExit) as exc_info:
        parse_args(["--replay-speed", "120"])
    assert exc_info.value.code == 2
    captured = capsys.readouterr()
    assert "replay" in captured.err.lower()


def test_app_config_validation():
    from pitwall.config import AppConfig

    with pytest.raises(ValueError):
        AppConfig(season=2026, replay_speed=0.0)

    with pytest.raises(ValueError):
        AppConfig(season=2026, replay_speed=700.0)

    with pytest.raises(ValueError):
        AppConfig(season=2026, replay_speed=0.5)

    config_1 = AppConfig(season=2026, replay_speed=1.0)
    assert config_1.replay_speed == 1.0

    config_600 = AppConfig(season=2026, replay_speed=600.0)
    assert config_600.replay_speed == 600.0


def test_build_app_plumbs_replay_config(tmp_path, monkeypatch):
    monkeypatch.setattr("pitwall.cli.default_season", lambda now=None: 2026)
    tmpdir = tmp_path / "replay_fixtures"
    tmpdir.mkdir()
    args = parse_args(["--replay", str(tmpdir), "--replay-speed", "120"])
    app = build_app(args)
    assert app.config.replay_dir == str(tmpdir)
    assert app.config.replay_speed == 120.0


def test_live_flag_happy_path():
    # parse_args(["--live"]) -> args.live is True, replay fields defaulted
    args = parse_args(["--live"])
    assert args.live is True
    assert args.replay is None
    assert args.replay_speed == DEFAULT_REPLAY_SPEED


def test_live_flag_mutual_exclusion(capsys, tmp_path):
    # ["--live", "--replay", "<dir>"] -> SystemExit with stderr containing cannot specify --live with --replay
    tmpdir = tmp_path / "replay_fixtures"
    tmpdir.mkdir()
    with pytest.raises(SystemExit) as exc_info:
        parse_args(["--live", "--replay", str(tmpdir)])
    assert exc_info.value.code == 2
    captured = capsys.readouterr()
    assert "cannot specify --live with --replay" in captured.err


def test_live_flag_speed_exclusion(capsys):
    # ["--live", "--replay-speed", "5"] -> the existing cannot specify --replay-speed without --replay
    with pytest.raises(SystemExit) as exc_info:
        parse_args(["--live", "--replay-speed", "5"])
    assert exc_info.value.code == 2
    captured = capsys.readouterr()
    assert "cannot specify --replay-speed without --replay" in captured.err


def test_build_app_propagates_live(monkeypatch):
    monkeypatch.setattr("pitwall.cli.default_season", lambda now=None: 2026)
    args = parse_args(["--live"])
    app = build_app(args)
    assert app.config.live is True


def test_f15_import_grep():
    import re
    from pathlib import Path

    pattern = re.compile(r"^\s+(import|from)\s")
    matches = []

    # Repo-relative paths derived from Path(__file__)
    repo_root = Path(__file__).resolve().parent.parent
    app_py = repo_root / "src" / "pitwall" / "app.py"
    cli_py = repo_root / "src" / "pitwall" / "cli.py"

    for file_path in [app_py, cli_py]:
        in_type_checking = False
        with open(file_path, encoding="utf-8") as f:
            for line_no, line in enumerate(f, 1):
                # iter15 re-pin: `if TYPE_CHECKING:` imports never execute at
                # runtime, so they are not the F15 hazard (--version headless).
                if line.startswith("if TYPE_CHECKING:"):
                    in_type_checking = True
                    continue
                if in_type_checking:
                    if line.strip() and not line.startswith((" ", "\t")):
                        in_type_checking = False
                    else:
                        continue
                if pattern.match(line):
                    matches.append(f"{file_path.name}:{line_no}:{line.rstrip()}")

    assert len(matches) == 1, f"Expected exactly one match, got: {matches}"
    assert "from pitwall.app import PitwallApp" in matches[0]
