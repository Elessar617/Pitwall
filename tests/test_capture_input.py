"""A session time that cannot be used, or a span past the window cap, is a recorded gap and not a crash."""

import json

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


def test_a_time_with_an_offset_is_asked_for_in_utc(tmp_path):
    world = FakeWorld()

    code = run(world, tmp_path, date_start="2026-05-24T21:00:00+02:00", date_end="2026-05-24T14:10:00-05:00")

    assert code == cap.EXIT_OK
    assert world.urls_for("/location?") == [cap.location_url(11291, 1, "2026-05-24T19:00:00", "2026-05-24T19:10:00")]


@pytest.mark.parametrize(
    ("start", "end"),
    [("0001-01-01T00:00:00+05:00", "2026-05-24T19:20:00Z"), ("2026-05-24T19:00:00Z", "9999-12-31T23:59:59-05:00")],
    ids=["before_year_1", "after_year_9999"],
)
def test_a_time_that_has_no_utc_date_is_a_gap(tmp_path, start, end):
    world = FakeWorld()

    code = run(world, tmp_path, date_start=start, date_end=end)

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


LIMIT = 50
TOO_DEEP = "JSON is nested too deep"
SHAPES = {"lists": "l", "objects": "o", "mix": "lo"}


def nested(shape: str, levels: int) -> object:
    """Return a value with exactly this many levels of lists and objects. The shape is a cycle of l and o."""
    value: object = []
    for turn in range(levels - 1):
        value = [value] if shape[turn % len(shape)] == "l" else {"k": value}
    return value


def answer_of_depth(shape: str, levels: int) -> object:
    """The list of rows is level 1 and the row is level 2, so the value below it has levels - 2 levels."""
    return [{"k": nested(shape, levels - 2)}]


def serving(fragment: str, data: object):
    return lambda url, _i: ok(data) if fragment in url else None


def test_the_depth_limit_is_50():
    assert cap.MAX_JSON_DEPTH == LIMIT


@pytest.mark.parametrize("shape", SHAPES)
def test_an_answer_of_exactly_the_depth_limit_is_written(tmp_path, shape):
    data = answer_of_depth(SHAPES[shape], LIMIT)
    world = FakeWorld(serving("/laps?", data))

    code = run(world, tmp_path)

    assert code == cap.EXIT_OK
    assert read_manifest(tmp_path)["gaps"] == []
    assert json.loads((tmp_path / "1285_11291" / "laps.json").read_text(encoding="utf-8")) == data


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("fragment", ["/laps?", "/sessions?", "/location?"])
def test_an_answer_one_level_over_the_limit_is_a_gap(tmp_path, shape, fragment):
    world = FakeWorld(serving(fragment, answer_of_depth(SHAPES[shape], LIMIT + 1)))

    code = run(world, tmp_path, date_start=None, date_end=None)

    assert code == cap.EXIT_INCOMPLETE
    manifest = read_manifest(tmp_path)
    assert manifest["complete"] is False
    assert manifest["gaps"]
    assert {gap["cause"] for gap in manifest["gaps"]} == {TOO_DEEP}


@pytest.mark.parametrize("levels", [900, 1500, 3000, 9000])
def test_a_deeply_nested_answer_is_a_gap_and_the_manifest_is_written(tmp_path, levels):
    world = FakeWorld(serving("/laps?", answer_of_depth("l", levels)))

    code = run(world, tmp_path)

    assert code == cap.EXIT_INCOMPLETE
    assert read_manifest(tmp_path)["gaps"] == [{"kind": "stream", "name": "laps", "cause": TOO_DEEP}]
    assert not (tmp_path / "1285_11291" / "laps.json").exists()
