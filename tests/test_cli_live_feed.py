"""`--live` runs on the free feed with no login (SPEC 23, criterion 31)."""

import pytest

from pitwall.cli import HELP_EPILOG, build_app, build_parser, main, parse_args

OLD_EPILOG = """examples:
  pitwall
  pitwall --demo
  pitwall --demo --replay-speed 10
  pitwall --replay DIR
  pitwall --live

keys:
  s schedule, n standings, r results, p profiles, l live, g game, v views, q quit
"""


class SentinelApp:
    """Stands in for the app: run() returns at once, so no terminal opens."""

    return_code = None

    def run(self):
        return None


@pytest.fixture
def built(monkeypatch):
    """Record the arguments of each call to build_app. The sentinel replaces the interactive app."""
    calls: list[tuple[object, ...]] = []

    def fake_build_app(*arguments):
        calls.append(arguments)
        return SentinelApp()

    monkeypatch.setattr("pitwall.cli.build_app", fake_build_app)
    return calls


def test_live_flag_builds_the_feed_config():
    live = build_app(parse_args(["--live"]))
    other = build_app(parse_args([]))

    assert live.config.live is True
    assert other.config.live is False
    assert not hasattr(live, "openf1_credentials")


LOGIN_VALUES = [
    {},
    {"OPENF1_USERNAME": "u"},
    {"OPENF1_PASSWORD": "pw-SECRET-1"},
    {"OPENF1_USERNAME": "u", "OPENF1_PASSWORD": ""},
    {"OPENF1_USERNAME": "\udcff", "OPENF1_PASSWORD": "pw"},
    {"OPENF1_USERNAME": "user-SECRET-0", "OPENF1_PASSWORD": "pw-\udcff-SECRET-1"},
    {"OPENF1_USERNAME": "u", "OPENF1_PASSWORD": "pw-SECRET-1"},
]


@pytest.mark.parametrize("argv", [["--live"], []], ids=["live", "no-flags"])
@pytest.mark.parametrize("values", LOGIN_VALUES)
def test_the_openf1_login_variables_have_no_effect(built, capsys, monkeypatch, argv, values):
    for name, value in values.items():
        monkeypatch.setenv(name, value)

    code = main(argv)

    captured = capsys.readouterr()
    assert code == 0
    assert (captured.out, captured.err) == ("", "")
    ((arguments,),) = built
    assert arguments.live is bool(argv)


def test_live_help_names_the_free_feed(capsys):
    live_action = next(a for a in build_parser()._actions if "--live" in a.option_strings)
    with pytest.raises(SystemExit) as caught:
        parse_args(["--help"])
    out = capsys.readouterr().out

    assert caught.value.code == 0
    help_text = live_action.help or ""
    assert "free F1 live-timing feed" in help_text
    assert "OpenF1" not in help_text
    assert "free F1 live-timing feed" in " ".join(out.split())
    assert HELP_EPILOG == OLD_EPILOG
