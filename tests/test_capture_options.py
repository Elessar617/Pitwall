"""A capture with --drivers, with one time, with an empty time or with two unusable times is a usage error.

The script then sends no request and writes no file.
"""

import functools

import capture_openf1_session as cap
import pytest
from test_capture_network import END_TWO_WINDOWS as END
from test_capture_network import START, FakeWorld, read_manifest, run

DRIVERS_ERROR = "Usage error: --drivers works only with --plan-only. A capture takes the drivers from the session.\n"
TIMES_ERROR = "Usage error: give both --date-start and --date-end, or give neither. An empty value does not count.\n"
PAIR_ERROR = (
    "Usage error: --date-start and --date-end must be times with an offset on both or on neither, "
    "and the end must come after the start\n"
)
NO_TIME_ERROR = "Usage error: Invalid isoformat string: 'not a time'\n"
UNUSABLE_PAIRS = {
    "end_before_start": (END, START, PAIR_ERROR),
    "end_equal_to_start": (START, START, PAIR_ERROR),
    "offset_on_the_start_only": (START + "Z", END, PAIR_ERROR),
    "offset_on_the_end_only": (START, END + "+00:00", PAIR_ERROR),
    "end_before_start_in_utc": (START + "+00:00", END + "+02:00", PAIR_ERROR),
    "no_window_after_the_end": ("9999-12-31T23:00:00", "9999-12-31T23:59:59", PAIR_ERROR),
    "start_is_no_time": ("not a time", END, NO_TIME_ERROR),
    "end_is_no_time": (START, "not a time", NO_TIME_ERROR),
    "no_utc_date": (
        "0001-01-01T00:00:00+05:00",
        END + "Z",
        "Usage error: a time must be in the years 1 to 9999 in UTC\n",
    ),
}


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


@pytest.mark.parametrize(
    "options",
    [
        ["--date-start", START],
        ["--date-end", END],
        ["--date-start", ""],
        ["--date-end", ""],
        ["--date-start", "", "--date-end", ""],
        ["--date-start", START, "--date-end", ""],
        ["--date-start", "", "--date-end", END],
    ],
)
def test_one_time_or_an_empty_time_is_a_usage_error(world, tmp_path, capsys, options):
    assert_refused(world, tmp_path, capsys, options, TIMES_ERROR)


@pytest.mark.parametrize("pair", UNUSABLE_PAIRS.values(), ids=UNUSABLE_PAIRS.keys())
def test_two_times_that_the_script_cannot_use_are_a_usage_error(world, tmp_path, capsys, pair):
    start, end, error = pair
    assert_refused(world, tmp_path, capsys, ["--date-start", start, "--date-end", end], error)


def test_a_refused_pair_of_times_keeps_an_earlier_capture(world, tmp_path):
    assert cap.main(["1285", "11291"]) == cap.EXIT_OK
    assert read_manifest(tmp_path)["complete"] is True
    earlier = {path.name: path.read_bytes() for path in (tmp_path / "1285_11291").iterdir()}
    requests = len(world.calls)

    assert cap.main(["1285", "11291", "--date-start", END, "--date-end", START]) == cap.EXIT_USAGE

    assert {path.name: path.read_bytes() for path in (tmp_path / "1285_11291").iterdir()} == earlier
    assert len(world.calls) == requests


def test_both_times_go_to_the_capture(world):
    assert cap.main(["1285", "11291", "--date-start", START, "--date-end", END]) == cap.EXIT_OK

    assert world.urls_for("/sessions?") == []
    assert len(world.urls_for("/location?")) == 2


@pytest.mark.parametrize(("start", "end"), [(START, None), (None, END), ("", ""), ("", None)])
def test_capture_session_replaces_no_given_time(tmp_path, start, end):
    fake = FakeWorld()

    assert run(fake, tmp_path, date_start=start, date_end=end) == cap.EXIT_INCOMPLETE

    assert read_manifest(tmp_path)["gaps"] == [{"kind": "session_times", "cause": "no start or end time"}]
    assert fake.urls_for("/sessions?") == []
    assert fake.urls_for("/location?") == []


def test_the_help_says_that_the_two_times_belong_together(capsys):
    with pytest.raises(SystemExit):
        cap.main(["--help"])

    words = " ".join(capsys.readouterr().out.split())
    assert "Start time, in UTC when it has no offset. Give it with --date-end" in words
    assert "End time, in UTC when it has no offset. Give it with --date-start" in words
    assert "Give an offset on both times or on neither." in words


def test_plan_only_names_the_options_that_it_needs(capsys):
    assert cap.main(["1285", "11291", "--plan-only", "--drivers", "1"]) == cap.EXIT_USAGE

    assert capsys.readouterr().err == "Usage error: --plan-only needs --date-start, --date-end and --drivers.\n"
