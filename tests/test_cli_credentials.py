import pytest

from pitwall.cli import parse_args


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
