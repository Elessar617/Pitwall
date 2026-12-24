"""An option that a capture cannot use is a usage error. It stops the script before the first request."""

import functools

import capture_openf1_session as cap
import pytest
from test_capture_network import FakeWorld

DRIVERS_ERROR = "Usage error: --drivers works only with --plan-only. A capture takes the drivers from the session.\n"


@pytest.fixture
def world(monkeypatch, tmp_path):
    """Give `main` a fake network and a folder of the test. A refused run must leave both empty."""
    fake = FakeWorld()
    capture = functools.partial(
        cap.run_network_capture, fetch=fake.fetch, sleep=fake.sleep, clock=fake.clock, fixtures_root=tmp_path
    )
    monkeypatch.setattr(cap, "run_network_capture", capture)
    return fake


def assert_refused(world, tmp_path, capsys, options, error):
    code = cap.main(["1285", "11291", *options])

    captured = capsys.readouterr()
    assert (code, captured.out, captured.err) == (cap.EXIT_USAGE, "", error)
    assert world.calls == []
    assert list(tmp_path.iterdir()) == []


def test_a_capture_with_no_option_runs(world, tmp_path):
    assert cap.main(["1285", "11291"]) == cap.EXIT_OK

    assert (tmp_path / "1285_11291" / "manifest.json").is_file()


@pytest.mark.parametrize("value", ["1,4", "", "one"])
def test_drivers_without_plan_only_is_a_usage_error(world, tmp_path, capsys, value):
    assert_refused(world, tmp_path, capsys, ["--drivers", value], DRIVERS_ERROR)


def test_the_help_says_that_drivers_belongs_to_plan_only(capsys):
    with pytest.raises(SystemExit):
        cap.main(["--help"])

    words = " ".join(capsys.readouterr().out.split())
    assert "Comma-separated driver numbers. Only with --plan-only" in words
