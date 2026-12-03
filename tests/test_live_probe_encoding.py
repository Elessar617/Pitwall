"""AC-34 at the probe entry point: exit 2, the usage text on stderr, no request, no output folder."""

import live_probe
import pytest
from live_probe import main
from live_probe_checks import EXIT_USAGE

ENC_U = "OPENF1_USERNAME is not valid UTF-8 text. Set it to plain text and start again."
ENC_P = "OPENF1_PASSWORD is not valid UTF-8 text. Set it to plain text and start again."
BAD_PASSWORD = "pw-\udcff-SECRET-1"  # noqa: S105 - made-up test value


@pytest.mark.parametrize(
    ("environ", "message"),
    [
        ({"OPENF1_USERNAME": "\udcff", "OPENF1_PASSWORD": "pw"}, ENC_U),
        ({"OPENF1_USERNAME": "user-SECRET-0", "OPENF1_PASSWORD": BAD_PASSWORD}, ENC_P),
    ],
)
def test_a_bad_login_value_exits_with_usage_before_any_request_or_folder(
    tmp_path, capsys, monkeypatch, environ, message
):
    out_dir = tmp_path / "out"
    started = []

    async def fake_run(args, credentials=None):
        started.append(credentials)
        return 0

    monkeypatch.setattr(live_probe, "_run", fake_run)

    code = main(["--out-dir", str(out_dir)], environ=environ)

    captured = capsys.readouterr()
    assert code == EXIT_USAGE
    assert captured.err == f"live_probe: {message}\n"
    assert "SECRET-1" not in captured.err + captured.out
    assert started == []
    assert not out_dir.exists()
