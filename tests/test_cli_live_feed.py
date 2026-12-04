"""`--live` runs on the free feed with no login (SPEC 23, criterion 31)."""

from collections.abc import Iterator, Mapping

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


class SpyEnvironment(Mapping[str, str]):
    """An environment that holds a login and counts each read of it."""

    def __init__(self, values: Mapping[str, str]) -> None:
        self._values = dict(values)
        self.reads = 0

    def __getitem__(self, key: str) -> str:
        self.reads += 1
        return self._values[key]

    def __iter__(self) -> Iterator[str]:
        self.reads += 1
        return iter(self._values)

    def __len__(self) -> int:
        self.reads += 1
        return len(self._values)

    def get(self, key, default=None):
        self.reads += 1
        return self._values.get(key, default)

    def __contains__(self, key: object) -> bool:
        self.reads += 1
        return key in self._values


@pytest.fixture
def built(monkeypatch):
    calls: list[tuple[object, object]] = []

    def fake_build_app(args, credentials=None):
        calls.append((args, credentials))
        return SentinelApp()

    monkeypatch.setattr("pitwall.cli.build_app", fake_build_app)
    return calls


def test_live_flag_builds_the_feed_config():
    live = build_app(parse_args(["--live"]))
    other = build_app(parse_args([]))

    assert (live.config.live, live.config.live_source) == (True, "feed")
    assert live.openf1_credentials is None
    assert (other.config.live, other.config.live_source) == (False, "openf1")


@pytest.mark.parametrize(
    "values",
    [
        {},
        {"OPENF1_USERNAME": "u"},
        {"OPENF1_PASSWORD": "pw-SECRET-1"},
        {"OPENF1_USERNAME": "u", "OPENF1_PASSWORD": ""},
        {"OPENF1_USERNAME": "\udcff", "OPENF1_PASSWORD": "pw"},
        {"OPENF1_USERNAME": "user-SECRET-0", "OPENF1_PASSWORD": "pw-\udcff-SECRET-1"},
        {"OPENF1_USERNAME": "u", "OPENF1_PASSWORD": "pw-SECRET-1"},
    ],
)
def test_live_ignores_the_openf1_login_variables(built, capsys, values):
    environ = SpyEnvironment(values)

    code = main(["--live"], environ=environ)

    captured = capsys.readouterr()
    assert code == 0
    assert (captured.out, captured.err) == ("", "")
    assert environ.reads == 0
    ((args, credentials),) = built
    assert credentials is None
    assert args.live is True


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
