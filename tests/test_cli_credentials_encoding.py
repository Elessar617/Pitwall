"""A bad login value does not stop the live start: --live reads no login (SPEC 23, criterion 32)."""

import pytest

from pitwall.cli import main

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
    "environ",
    [
        {"OPENF1_USERNAME": "\udcff", "OPENF1_PASSWORD": "pw"},
        {"OPENF1_USERNAME": "user-SECRET-0", "OPENF1_PASSWORD": BAD_PASSWORD},
    ],
)
def test_a_bad_login_value_does_not_stop_the_live_start(built, capsys, environ):
    code = main(["--live"], environ=environ)

    captured = capsys.readouterr()
    assert code == 0
    assert captured.err == ""
    assert captured.out == ""
    assert built == [None]


def test_without_live_the_bad_value_is_not_read(built, capsys):
    code = main([], environ={"OPENF1_USERNAME": "\udcff", "OPENF1_PASSWORD": "pw"})

    assert code == 0
    assert built == [None]
    assert capsys.readouterr().err == ""
