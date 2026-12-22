"""In-process tests for the OpenF1 capture network path.

The tests replace the HTTP call and the sleep with fakes. They never touch the network and never wait.
"""

import json
import shutil
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path

import capture_openf1_session as cap
import pytest

from pitwall.openf1.replay import load_session

START = "2026-05-24T19:00:00"
END_TWO_WINDOWS = "2026-05-24T19:20:00"
END_LONG = "2026-05-24T23:00:00"
STREAMS = ("drivers", "laps", "position", "intervals", "stints", "pit", "race_control")

Response = tuple[int, dict[str, str], str]
Handler = Callable[[str, int], Response | None]


def ok(data: object) -> Response:
    return 200, {}, json.dumps(data)


def reply(status: int, headers: dict[str, str] | None = None, body: str = "") -> Response:
    return status, headers or {}, body


class FakeWorld:
    """Fake HTTP layer plus a fake clock that only moves when the code sleeps."""

    def __init__(self, handler: Handler | None = None) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []
        self.calls: list[tuple[str, float]] = []
        self._handler = handler
        self._per_url: dict[str, int] = {}

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def fetch(self, url: str, timeout: float) -> Response:
        assert timeout > 0
        index = self._per_url.get(url, 0)
        self._per_url[url] = index + 1
        self.calls.append((url, self.now))
        if self._handler is not None:
            custom = self._handler(url, index)
            if custom is not None:
                return custom
        return self._default(url)

    @staticmethod
    def _default(url: str) -> Response:
        if "/drivers?" in url:
            return ok([{"driver_number": 1}])
        if "/sessions?" in url:
            return ok([{"date_start": START + "Z", "date_end": END_TWO_WINDOWS + "Z"}])
        if "/location?" in url:
            return ok([{"date": START, "driver_number": 1}])
        return ok([{"row": 1}])

    def urls_for(self, fragment: str) -> list[str]:
        return [url for url, _ in self.calls if fragment in url]


def run(
    world: FakeWorld, tmp_path: Path, date_start: str | None = START, date_end: str | None = END_TWO_WINDOWS
) -> int:
    return cap.run_network_capture(
        1285,
        11291,
        date_start,
        date_end,
        fetch=world.fetch,
        sleep=world.sleep,
        clock=world.clock,
        fixtures_root=tmp_path,
    )


def read_manifest(tmp_path: Path) -> dict:
    return json.loads((tmp_path / "1285_11291" / "manifest.json").read_text(encoding="utf-8"))


def test_clean_capture_exits_zero_and_keeps_legacy_manifest_fields(tmp_path):
    world = FakeWorld()
    assert run(world, tmp_path) == 0
    manifest = read_manifest(tmp_path)
    assert manifest["meeting_key"] == 1285
    assert manifest["session_key"] == 11291
    assert manifest["driver_count"] == 1
    assert manifest["location_records"] == 2
    assert manifest["gaps"] == []
    assert manifest["complete"] is True
    assert "captured_at" in manifest


def test_http_404_on_a_stream_counts_as_empty(tmp_path):
    world = FakeWorld(lambda url, _i: reply(404, body="Not found") if "/laps?" in url else None)
    assert run(world, tmp_path) == 0
    fixtures = tmp_path / "1285_11291"
    assert json.loads((fixtures / "laps.json").read_text(encoding="utf-8")) == []
    assert read_manifest(tmp_path)["gaps"] == []


def test_http_404_on_a_location_window_counts_as_empty(tmp_path):
    world = FakeWorld(lambda url, _i: reply(404) if "/location?" in url else None)
    assert run(world, tmp_path) == 0
    assert read_manifest(tmp_path)["location_records"] == 0
    assert read_manifest(tmp_path)["gaps"] == []


def test_failed_stream_exits_incomplete_and_records_the_gap(tmp_path):
    world = FakeWorld(lambda url, _i: reply(500, body="boom") if "/pit?" in url else None)
    assert run(world, tmp_path) == cap.EXIT_INCOMPLETE
    assert cap.EXIT_INCOMPLETE == 3
    manifest = read_manifest(tmp_path)
    assert manifest["complete"] is False
    assert manifest["gaps"] == [{"kind": "stream", "name": "pit", "cause": "HTTP 500"}]
    fixtures = tmp_path / "1285_11291"
    assert (fixtures / "laps.json").exists()
    assert not (fixtures / "pit.json").exists()


def test_failed_location_window_exits_incomplete_and_keeps_other_windows(tmp_path):
    world = FakeWorld(lambda url, _i: reply(503) if "19:10:00&date%3C2026-05-24T19:20:00" in url else None)
    assert run(world, tmp_path) == cap.EXIT_INCOMPLETE
    manifest = read_manifest(tmp_path)
    assert manifest["gaps"] == [
        {
            "kind": "location_window",
            "driver_number": 1,
            "start": "2026-05-24T19:10:00",
            "end": "2026-05-24T19:20:00",
            "cause": "HTTP 503",
        }
    ]
    assert manifest["location_records"] == 1
    assert (tmp_path / "1285_11291" / "location.json").exists()


def test_non_json_body_is_a_gap(tmp_path):
    world = FakeWorld(lambda url, _i: reply(200, body="<html>") if "/stints?" in url else None)
    assert run(world, tmp_path) == cap.EXIT_INCOMPLETE
    assert read_manifest(tmp_path)["gaps"] == [{"kind": "stream", "name": "stints", "cause": "non-JSON body"}]


def test_every_stream_failing_still_writes_a_manifest_with_all_gaps(tmp_path):
    world = FakeWorld(lambda url, _i: reply(500) if any(f"/{s}?" in url for s in STREAMS) else None)
    assert run(world, tmp_path) == cap.EXIT_INCOMPLETE
    assert [g["name"] for g in read_manifest(tmp_path)["gaps"]] == list(STREAMS)


def test_unresolvable_session_times_are_a_gap(tmp_path):
    world = FakeWorld(lambda url, _i: reply(404) if "/sessions?" in url else None)
    assert run(world, tmp_path, date_start=None, date_end=None) == cap.EXIT_INCOMPLETE
    manifest = read_manifest(tmp_path)
    assert manifest["gaps"] == [{"kind": "session_times", "cause": "session not found"}]
    assert world.urls_for("/location?") == []


def test_session_times_come_from_the_sessions_endpoint_when_not_given(tmp_path):
    world = FakeWorld()
    assert run(world, tmp_path, date_start=None, date_end=None) == 0
    assert len(world.urls_for("/sessions?")) == 1
    assert len(world.urls_for("/location?")) == 2


def session_row(**fields: object) -> Handler:
    """Answer the sessions request with one row: usable times, and the given fields."""
    row = {"date_start": START + "Z", "date_end": END_TWO_WINDOWS + "Z", **fields}
    return lambda url, _i: ok([row]) if "/sessions?" in url else None


def test_the_manifest_holds_the_circuit_name_of_the_session_row(tmp_path):
    world = FakeWorld(session_row(circuit_short_name="Spa-Francorchamps"))
    assert run(world, tmp_path, date_start=None, date_end=None) == 0
    assert read_manifest(tmp_path)["circuit_short_name"] == "Spa-Francorchamps"
    assert len(world.urls_for("/sessions?")) == 1


@pytest.mark.parametrize("fields", [{}, *({"circuit_short_name": bad} for bad in (None, 7, ["Monza"]))])
def test_a_session_row_with_no_circuit_name_is_no_gap(tmp_path, fields):
    world = FakeWorld(session_row(**fields))
    assert run(world, tmp_path, date_start=None, date_end=None) == 0
    manifest = read_manifest(tmp_path)
    assert manifest["circuit_short_name"] is None
    assert (manifest["complete"], manifest["gaps"]) == (True, [])


def test_a_session_row_with_bad_times_still_gives_the_circuit_name(tmp_path):
    world = FakeWorld(session_row(date_end=START + "Z", circuit_short_name="Monza"))
    assert run(world, tmp_path, date_start=None, date_end=None) == cap.EXIT_INCOMPLETE
    assert read_manifest(tmp_path)["circuit_short_name"] == "Monza"


def test_a_capture_with_both_times_given_asks_for_no_session_and_has_no_circuit_name(tmp_path):
    world = FakeWorld(session_row(circuit_short_name="Monza"))
    assert run(world, tmp_path) == 0
    assert world.urls_for("/sessions?") == []
    assert read_manifest(tmp_path)["circuit_short_name"] is None


def test_a_replay_reads_the_circuit_name_that_the_capture_writes(tmp_path, recording_with):
    world = FakeWorld(session_row(circuit_short_name="Monza"))
    run(world, tmp_path, date_start=None, date_end=None)
    recording = recording_with(circuit_short_name=...)
    shutil.copy(tmp_path / "1285_11291" / "manifest.json", recording / "manifest.json")
    assert load_session(recording).circuit_name == "Monza"


def test_requests_are_spaced_by_the_fake_clock(tmp_path):
    world = FakeWorld()
    assert run(world, tmp_path) == 0
    assert len(world.calls) == 7 + 2
    assert len(world.sleeps) == len(world.calls) - 1
    stamps = [stamp for _, stamp in world.calls]
    assert all(later - earlier >= 2.0 for earlier, later in pairwise(stamps))


def test_no_sliding_sixty_second_window_holds_more_than_thirty_requests(tmp_path):
    three = [{"driver_number": n} for n in (1, 2, 3)]
    world = FakeWorld(lambda url, _i: ok(three) if "/drivers?" in url else None)
    assert run(world, tmp_path, date_end=END_LONG) == 0
    stamps = [stamp for _, stamp in world.calls]
    assert len(stamps) > 60
    worst = max(sum(1 for t in stamps if first <= t <= first + 60.0) for first in stamps)
    assert worst <= 30


def test_429_with_retry_after_waits_that_long_then_succeeds(tmp_path):
    world = FakeWorld(lambda url, i: reply(429, {"Retry-After": "7"}) if "/laps?" in url and i == 0 else None)
    assert run(world, tmp_path) == 0
    assert 7.0 in world.sleeps
    assert len(world.urls_for("/laps?")) == 2
    assert read_manifest(tmp_path)["gaps"] == []


def test_retry_after_is_capped_at_sixty_seconds(tmp_path):
    world = FakeWorld(lambda url, i: reply(429, {"retry-after": "100000"}) if "/laps?" in url and i == 0 else None)
    assert run(world, tmp_path) == 0
    assert 60.0 in world.sleeps
    assert max(world.sleeps) == 60.0


def test_429_without_retry_after_backs_off_with_doubling_waits(tmp_path):
    world = FakeWorld(lambda url, i: reply(429) if "/laps?" in url and i < 2 else None)
    assert run(world, tmp_path) == 0
    backoffs = [s for s in world.sleeps if s not in (cap.MIN_INTERVAL_S,)]
    assert backoffs == [5.0, 10.0]


def test_429_with_unparsable_retry_after_uses_the_backoff(tmp_path):
    handler: Handler = lambda url, i: reply(429, {"Retry-After": "soon"}) if "/laps?" in url and i == 0 else None
    world = FakeWorld(handler)
    assert run(world, tmp_path) == 0
    assert 5.0 in world.sleeps


def test_retry_bound_stops_after_max_attempts_and_records_a_gap(tmp_path):
    world = FakeWorld(lambda url, _i: reply(429, {"Retry-After": "1"}) if "/laps?" in url else None)
    assert run(world, tmp_path) == cap.EXIT_INCOMPLETE
    assert len(world.urls_for("/laps?")) == cap.MAX_ATTEMPTS
    assert read_manifest(tmp_path)["gaps"] == [{"kind": "stream", "name": "laps", "cause": "HTTP 429"}]


def test_transport_error_retries_within_the_bound_then_records_a_gap(tmp_path):
    world = FakeWorld(lambda url, _i: reply(0, body="timed out") if "/intervals?" in url else None)
    assert run(world, tmp_path) == cap.EXIT_INCOMPLETE
    assert len(world.urls_for("/intervals?")) == cap.MAX_ATTEMPTS
    assert read_manifest(tmp_path)["gaps"] == [{"kind": "stream", "name": "intervals", "cause": "transport error"}]


def test_a_500_is_not_retried(tmp_path):
    world = FakeWorld(lambda url, _i: reply(500) if "/pit?" in url else None)
    run(world, tmp_path)
    assert len(world.urls_for("/pit?")) == 1


def test_help_documents_the_exit_codes(capsys):
    with pytest.raises(SystemExit) as raised:
        cap.main(["--help"])
    assert raised.value.code == 0
    out = capsys.readouterr().out
    assert "Exit codes" in out
    assert "0  " in out
    assert "2  " in out
    assert "3  " in out
    assert "4  a file or its folder cannot be written" in out


def test_module_docstring_documents_the_exit_codes():
    assert cap.__doc__ is not None
    assert "Exit codes" in cap.__doc__
    assert "4  a file or its folder cannot be written" in cap.__doc__


def test_usage_error_returns_two_in_process(capsys):
    assert cap.main(["1285", "11291", "--plan-only"]) == 2
    assert "Usage error" in capsys.readouterr().err
