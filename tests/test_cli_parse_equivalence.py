"""parse_args keeps its namespace and its error lines.

The rows come from the parse_args that stood before the split (the table is the output of a derivation
script that ran against that code). Each row is the argv and either the three old namespace keys or the
exit code with the last line of stderr. The option --refresh-interval had no effect and is gone, so its
two rows show the refusal.
"""

import pytest

from pitwall.cli import parse_args

NAMESPACE_KEYS = ("replay", "replay_speed", "live")

PARSE_ROWS = [
    pytest.param([], ("namespace", {"replay": None, "replay_speed": 60.0, "live": False}), id="no-argument"),
    pytest.param(
        ["--refresh-interval", "5"],
        ("exit", 2, "pitwall: error: unrecognized arguments: --refresh-interval 5"),
        id="removed-option",
    ),
    pytest.param(
        ["--replay", "."],
        ("namespace", {"replay": ".", "replay_speed": 60.0, "live": False}),
        id="replay-dot",
    ),
    pytest.param(
        ["--replay", ""],
        ("namespace", {"replay": "", "replay_speed": 60.0, "live": False}),
        id="replay-empty",
    ),
    pytest.param(
        ["--replay", "no-such-folder-for-pitwall"],
        ("exit", 2, "pitwall: error: replay directory does not exist: no-such-folder-for-pitwall"),
        id="replay-missing",
    ),
    pytest.param(
        ["--replay-speed", "10"],
        ("exit", 2, "pitwall: error: cannot specify --replay-speed without --replay"),
        id="speed-without-replay",
    ),
    pytest.param(
        ["--replay", ".", "--replay-speed", "0.5"],
        ("exit", 2, "pitwall: error: replay-speed must be between 1.0 and 600.0"),
        id="speed-0.5",
    ),
    pytest.param(
        ["--replay", ".", "--replay-speed", "1"],
        ("namespace", {"replay": ".", "replay_speed": 1.0, "live": False}),
        id="speed-1",
    ),
    pytest.param(
        ["--replay", ".", "--replay-speed", "600"],
        ("namespace", {"replay": ".", "replay_speed": 600.0, "live": False}),
        id="speed-600",
    ),
    pytest.param(
        ["--replay", ".", "--replay-speed", "601"],
        ("exit", 2, "pitwall: error: replay-speed must be between 1.0 and 600.0"),
        id="speed-601",
    ),
    pytest.param(
        ["--replay", ".", "--replay-speed", "abc"],
        ("exit", 2, "pitwall: error: argument --replay-speed: invalid float value: 'abc'"),
        id="speed-abc",
    ),
    pytest.param(
        ["--replay", ".", "--replay-speed", "0"],
        ("exit", 2, "pitwall: error: replay-speed must be between 1.0 and 600.0"),
        id="speed-0",
    ),
    pytest.param(["--live"], ("namespace", {"replay": None, "replay_speed": 60.0, "live": True}), id="live"),
    pytest.param(
        ["--live", "--replay", "."],
        ("exit", 2, "pitwall: error: cannot specify --live with --replay"),
        id="live-with-replay",
    ),
    pytest.param(
        ["--live", "--replay", "no-such-folder-for-pitwall"],
        ("exit", 2, "pitwall: error: cannot specify --live with --replay"),
        id="live-with-missing-replay",
    ),
    pytest.param(["--version"], ("exit", 0, ""), id="version"),
    pytest.param(["--help"], ("exit", 0, ""), id="help"),
    pytest.param(["--bogus"], ("exit", 2, "pitwall: error: unrecognized arguments: --bogus"), id="unknown-option"),
    pytest.param(
        ["--refresh-interval", "4", "--live", "--replay", "."],
        ("exit", 2, "pitwall: error: unrecognized arguments: --refresh-interval 4"),
        id="order-removed-option-first",
    ),
    pytest.param(
        ["--replay", "no-such-folder-for-pitwall", "--live"],
        ("exit", 2, "pitwall: error: cannot specify --live with --replay"),
        id="order-live-before-missing-folder",
    ),
    pytest.param(
        ["--replay", "no-such-folder-for-pitwall", "--replay-speed", "601"],
        ("exit", 2, "pitwall: error: replay directory does not exist: no-such-folder-for-pitwall"),
        id="order-missing-folder-before-speed-range",
    ),
]


def _outcome(argv, capsys):
    try:
        args = parse_args(argv)
    except SystemExit as exc:
        lines = capsys.readouterr().err.splitlines()
        return ("exit", exc.code, lines[-1] if lines else "")
    return ("namespace", {key: getattr(args, key) for key in NAMESPACE_KEYS})


@pytest.mark.parametrize(("argv", "expected"), PARSE_ROWS)
def test_parse_args_keeps_its_namespace_and_errors(argv, expected, capsys):
    assert _outcome(argv, capsys) == expected
