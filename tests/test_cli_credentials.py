import pytest

from pitwall.cli import build_app, main, parse_args
from pitwall.openf1.auth import OpenF1Credentials


class SentinelApp:
    """Stands in for the app: run() returns at once, so no terminal opens."""

    return_code = None

    def run(self):
        return None


@pytest.fixture
def built(monkeypatch):
    """Record each call to build_app. The sentinel replaces the interactive app."""
    calls: list[tuple[object, object]] = []

    def fake_build_app(args, credentials=None):
        calls.append((args, credentials))
        return SentinelApp()

    monkeypatch.setattr("pitwall.cli.build_app", fake_build_app)
    return calls


@pytest.mark.parametrize(
    "environ",
    [
        {"OPENF1_USERNAME": "u"},
        {"OPENF1_PASSWORD": "pw-SECRET-1"},
        {"OPENF1_USERNAME": "u", "OPENF1_PASSWORD": ""},
    ],
)
def test_half_a_login_does_not_stop_the_live_start(built, capsys, environ):
    code = main(["--live"], environ=environ)

    captured = capsys.readouterr()
    assert code == 0
    assert captured.err == ""
    assert captured.out == ""
    ((args, credentials),) = built
    assert credentials is None
    assert args.live is True


def test_a_full_login_is_not_handed_to_build_app(built, capsys):
    code = main(["--live"], environ={"OPENF1_USERNAME": "u", "OPENF1_PASSWORD": "pw-SECRET-1"})

    captured = capsys.readouterr()
    assert code == 0
    assert (captured.out, captured.err) == ("", "")
    ((args, credentials),) = built
    assert credentials is None
    assert args.live is True


def test_no_login_gives_none(built):
    main(["--live"], environ={})

    ((_args, credentials),) = built
    assert credentials is None


def test_without_live_the_environment_is_not_read(built, capsys):
    code = main([], environ={"OPENF1_USERNAME": "u"})

    assert code == 0
    ((_args, credentials),) = built
    assert credentials is None
    assert capsys.readouterr().err == ""


def test_default_environment_is_not_read_for_live(built, monkeypatch, capsys):
    monkeypatch.setenv("OPENF1_USERNAME", "proc-user")
    monkeypatch.setenv("OPENF1_PASSWORD", "pw-SECRET-1")

    code = main(["--live"])

    captured = capsys.readouterr()
    assert code == 0
    assert (captured.out, captured.err) == ("", "")
    ((_args, credentials),) = built
    assert credentials is None


def test_build_app_hands_the_login_to_the_app():
    creds = OpenF1Credentials(username="u", password="pw-SECRET-1")  # noqa: S106 - made-up test value

    assert build_app(parse_args(["--live"]), creds).openf1_credentials is creds
    assert build_app(parse_args(["--live"])).openf1_credentials is None


@pytest.mark.parametrize("flag", ["--password", "--username", "--token"])
def test_no_command_line_flag_takes_a_secret(flag, capsys):
    with pytest.raises(SystemExit) as caught:
        parse_args(["--live", flag, "x"])

    assert caught.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


def test_help_text_names_no_secret_option(capsys):
    with pytest.raises(SystemExit) as caught:
        parse_args(["--help"])

    out = capsys.readouterr().out
    assert caught.value.code == 0
    assert "password" not in out.lower()
    assert "--username" not in out
    assert "--token" not in out
