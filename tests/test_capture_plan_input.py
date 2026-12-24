"""A plan-only run checks its values before it prints, and says when it cuts the windows."""

import re

import capture_openf1_session as cap
import pytest

START = "2026-05-24T19:00:00"
USAGE = "Usage error: "
BAD_PLANS = {
    "not_a_time": ("not a time", "2026-05-24T19:20:00", "1"),
    "naive_and_aware": (START, "2026-05-24T19:20:00Z", "1"),
    "no_utc_date": ("0001-01-01T00:00:00+05:00", "2026-05-24T19:20:00Z", "1"),
    "year_9999": ("9999-12-31T23:00:00", "9999-12-31T23:59:59", "1"),
    "end_before_start": ("2026-05-24T19:20:00", START, "1"),
    "end_equal_to_start": (START, START, "1"),
    "drivers_not_numbers": (START, "2026-05-24T19:20:00", "one,two"),
}


def plan(start: str, end: str, drivers: str) -> int:
    return cap.main(["1285", "11291", "--plan-only", "--date-start", start, "--date-end", end, "--drivers", drivers])


@pytest.mark.parametrize("case", BAD_PLANS)
def test_plan_only_with_an_unusable_value_is_a_usage_error(capsys, case):
    code = plan(*BAD_PLANS[case])

    captured = capsys.readouterr()
    assert code == cap.EXIT_USAGE
    assert captured.out == ""
    assert captured.err.startswith(USAGE)
    assert len(captured.err.splitlines()) == 1


@pytest.mark.parametrize("drivers", [",", " ", " , ,", "one,two", "1,x"])
def test_plan_only_with_no_usable_driver_list_says_what_the_list_must_hold(capsys, drivers):
    assert plan(START, "2026-05-24T19:20:00", drivers) == cap.EXIT_USAGE

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "Usage error: --drivers must be a comma-separated list of one or more whole numbers\n"


def test_plan_only_skips_an_empty_part_of_the_driver_list(capsys):
    assert plan(START, "2026-05-24T19:20:00", "1, ,4,") == cap.EXIT_OK

    # The span holds two windows of 10 minutes, so each driver has two location addresses.
    assert re.findall(r"driver_number=(\d+)", capsys.readouterr().out) == ["1", "1", "4", "4"]


@pytest.mark.parametrize(
    ("start", "end"),
    [(START, "2026-05-24T19:20:00Z"), ("2026-05-24T19:00:00Z", "2026-05-24T19:20:00")],
    ids=["offset_on_the_end_only", "offset_on_the_start_only"],
)
def test_plan_only_names_the_cause_when_only_one_time_has_an_offset(capsys, start, end):
    assert plan(start, end, "1") == cap.EXIT_USAGE

    assert "with an offset on both or on neither" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("end", "windows", "cut"),
    [("2026-05-26T04:20:01", cap.MAX_WINDOWS_CAP, True), ("2026-05-26T04:20:00", cap.MAX_WINDOWS_CAP, False)],
    ids=["2000_minutes_and_one_second", "exactly_2000_minutes"],
)
def test_plan_only_says_that_it_cut_the_windows(capsys, end, windows, cut):
    code = plan(START, end, "1")

    captured = capsys.readouterr()
    assert code == cap.EXIT_OK
    assert len(captured.out.splitlines()) == len(cap.STREAMS) + windows
    expected = f"Plan cut at {cap.MAX_WINDOWS_CAP} windows for each driver.\n" if cut else ""
    assert captured.err == expected
