"""A session time that cannot be used, or a span past the window cap, is a recorded gap and not a crash."""

import capture_openf1_session as cap
import pytest
from test_capture_network import FakeWorld, ok, read_manifest, run

START = "2026-05-24T19:00:00"
TIME_GAP = [{"kind": "session_times", "cause": "invalid start or end time"}]
# The span of exactly 200 windows of 10 minutes is 2000 minutes: 19:00:00 plus 2000 minutes.
CAP_END = "2026-05-26T04:20:00"
BAD_TIMES = {
    "not_text": (5, 7),
    "not_text_list_and_bool": ([1], True),
    "naive_and_aware": (START, "2026-05-24T19:20:00Z"),
    "year_9999": ("9999-12-31T23:00:00", "9999-12-31T23:59:59"),
    "end_before_start": ("2026-05-24T19:20:00", START),
    "end_equal_to_start": (START, START),
}


def sessions_row(start, end):
    return lambda url, _i: ok([{"date_start": start, "date_end": end}]) if "/sessions?" in url else None


@pytest.mark.parametrize("case", BAD_TIMES)
def test_a_session_row_with_a_bad_time_is_a_session_times_gap(tmp_path, case):
    world = FakeWorld(sessions_row(*BAD_TIMES[case]))

    code = run(world, tmp_path, date_start=None, date_end=None)

    assert code == cap.EXIT_INCOMPLETE
    manifest = read_manifest(tmp_path)
    assert manifest["complete"] is False
    assert manifest["gaps"] == TIME_GAP
    assert (tmp_path / "1285_11291" / "drivers.json").exists()
    assert world.urls_for("/location?") == []


def test_override_times_that_mix_naive_and_aware_are_a_gap(tmp_path):
    world = FakeWorld()

    code = run(world, tmp_path, date_start=START, date_end="2026-05-24T19:20:00Z")

    assert code == cap.EXIT_INCOMPLETE
    assert read_manifest(tmp_path)["gaps"] == TIME_GAP
    assert world.urls_for("/location?") == []


def test_a_session_over_the_window_cap_is_a_gap(tmp_path):
    world = FakeWorld()

    code = run(world, tmp_path, date_start=START, date_end="2026-05-26T04:20:01")

    assert code == cap.EXIT_INCOMPLETE
    manifest = read_manifest(tmp_path)
    assert manifest["complete"] is False
    assert manifest["gaps"] == [
        {
            "kind": "location_window",
            "driver_number": 1,
            "start": CAP_END,
            "end": "2026-05-26T04:20:01",
            "cause": "window cap reached",
        }
    ]
    assert len(world.urls_for("/location?")) == cap.MAX_WINDOWS_CAP


def test_a_session_of_exactly_the_window_cap_is_complete(tmp_path):
    world = FakeWorld()

    code = run(world, tmp_path, date_start=START, date_end=CAP_END)

    assert code == cap.EXIT_OK
    manifest = read_manifest(tmp_path)
    assert (manifest["complete"], manifest["gaps"]) == (True, [])


NOT_WHOLE_NUMBERS = {
    "list": [1],
    "object": {"a": 1},
    "null": None,
    "text": "3",
    "float": 1.5,
    "bool": True,
    "missing": ...,
}
# passes-by-design: these values are hashable, so the old code skipped them already. Only list and object raise.
PASSES_BY_DESIGN = {"null", "text", "float", "bool", "missing"}


def drivers_with(value):
    row = {} if value is ... else {"driver_number": value}
    return lambda url, _i: ok([row, {"driver_number": 3}]) if "/drivers?" in url else None


@pytest.mark.parametrize("case", NOT_WHOLE_NUMBERS)
def test_a_driver_number_that_is_not_a_whole_number_is_skipped_and_the_manifest_is_written(tmp_path, case):
    world = FakeWorld(drivers_with(NOT_WHOLE_NUMBERS[case]))

    code = run(world, tmp_path)

    assert code == cap.EXIT_OK
    manifest = read_manifest(tmp_path)
    assert (manifest["driver_count"], manifest["gaps"], manifest["complete"]) == (1, [], True)
    assert all("driver_number=3" in url for url in world.urls_for("/location?"))
    assert world.urls_for("/location?")
