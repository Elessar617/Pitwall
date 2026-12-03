"""AC-34 at the app entry point: exit 2, the usage text on stderr, no app, no value shown."""

import pytest

from pitwall.cli import main

ENC_U = "OPENF1_USERNAME is not valid UTF-8 text. Set it to plain text and start again."
ENC_P = "OPENF1_PASSWORD is not valid UTF-8 text. Set it to plain text and start again."
BAD_PASSWORD = "pw-\udcff-SECRET-1"  # noqa: S105 - made-up test value


@pytest.fixture
def built(monkeypatch):
    calls = []

    class Sentinel:
        return_code = None

        def run(self):
            return None

    def fake_build_app(args, credentials=None):
        calls.append(credentials)
        return Sentinel()

    monkeypatch.setattr("pitwall.cli.build_app", fake_build_app)
    return calls


@pytest.mark.parametrize(
    ("environ", "message"),
    [
        ({"OPENF1_USERNAME": "\udcff", "OPENF1_PASSWORD": "pw"}, ENC_U),
        ({"OPENF1_USERNAME": "user-SECRET-0", "OPENF1_PASSWORD": BAD_PASSWORD}, ENC_P),
    ],
)
def test_a_bad_login_value_stops_the_start_with_exit_two_and_the_text(built, capsys, environ, message):
    code = main(["--live"], environ=environ)

    captured = capsys.readouterr()
    assert code == 2
    assert captured.err == f"pitwall: error: {message}\n"
    assert captured.out == ""
    assert built == []


def test_without_live_the_bad_value_is_not_read(built, capsys):
    code = main([], environ={"OPENF1_USERNAME": "\udcff", "OPENF1_PASSWORD": "pw"})

    assert code == 0
    assert built == [None]
    assert capsys.readouterr().err == ""
