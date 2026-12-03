"""Behavior tests for the pure live-probe analysis (scripts/live_probe_checks.py)."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from live_probe_checks import (
    FREE_LIMITS,
    SPONSOR_LIMITS,
    analyze,
    check_access,
    check_cadence,
    check_crash,
    check_data_lag,
    check_discovery,
    check_live_data,
    check_map,
    check_map_caption,
    check_outage_drill,
    check_rate_limited,
    check_status_vocabulary,
    check_unexplained_retry,
    classify_status,
    data_head,
    max_in_window,
    retry_count,
)
from live_probe_report import render_markdown

T0 = datetime(2026, 12, 4, 9, 30, tzinfo=UTC)
SESSION_END = T0 + timedelta(hours=1)
SESSION_META = {
    "session_key": 11429,
    "session_name": "Practice 1",
    "circuit_short_name": "Yas Marina Circuit",
    "location": "Yas Island",
}


def at(seconds: float) -> str:
    """ISO timestamp `seconds` after the session start."""
    return (T0 + timedelta(seconds=seconds)).isoformat()


def http(seconds: float, path: str = "/v1/position", query: str = "session_key=11429", **over: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "kind": "http",
        "phase": "run-1",
        "ts": at(seconds),
        "method": "GET",
        "path": path,
        "query": query,
        "status": 200,
        "elapsed_ms": 120.0,
        "bytes": 2,
        "records": 0,
        "error": None,
        "detail": None,
        "injected": False,
    }
    record.update(over)
    return record


def discovery(seconds: float, **over: Any) -> dict[str, Any]:
    """The app's own session discovery request."""
    return http(seconds, "/v1/sessions", "session_key=latest", records=1, session=SESSION_META, **over)


def sample(seconds: float, status: str, **over: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "kind": "sample",
        "run": 1,
        "ts": at(seconds),
        "status": status,
        "changed": True,
        "table_shown": True,
        "table_rows": 22,
        "map_shown": False,
        "map_caption": "",
    }
    record.update(over)
    return record


def ticking(seconds: float, head_offset_s: float = 2.0, suffix: str = "", **over: Any) -> dict[str, Any]:
    """A data-bearing sample whose data head trails the sample time by `head_offset_s`."""
    head = T0 + timedelta(seconds=seconds - head_offset_s)
    return sample(seconds, f"Live · data to {head:%H:%M:%S} UTC{suffix}", **over)


def event(seconds: float, name: str, **over: Any) -> dict[str, Any]:
    record: dict[str, Any] = {"kind": "event", "ts": at(seconds), "name": name, "run": 1}
    record.update(over)
    return record


def watch(seconds: float, outcome: str, **over: Any) -> dict[str, Any]:
    record: dict[str, Any] = {"kind": "watch", "ts": at(seconds), "outcome": outcome, "http_status": None}
    record.update(over)
    return record


# --- primitives -------------------------------------------------------------


def test_max_in_window_counts_densest_span():
    times = [T0 + timedelta(seconds=s) for s in (0, 10, 20, 30, 31, 32, 33, 90)]
    assert max_in_window(times, 60.0) == 7


def test_max_in_window_excludes_event_exactly_one_window_later():
    times = [T0, T0 + timedelta(seconds=60)]
    assert max_in_window(times, 60.0) == 1


def test_max_in_window_is_zero_for_no_events():
    assert max_in_window([], 60.0) == 0


@pytest.mark.parametrize(
    ("status", "state"),
    [
        ("Connecting to live session…", "connecting"),
        ("No live session — start pitwall with --live or --replay <fixtures-dir>.", "not_live"),
        ("Live: Race — waiting for data…", "waiting"),
        ("Live: Race — waiting for data… · retrying (2)", "waiting"),
        ("Live · data to 20:32:29 UTC", "ticking"),
        ("Live · data to 20:32:29 UTC · retrying (1)", "ticking"),
        ("Live · data to 20:32:29 UTC · view: Top 10", "ticking"),
        ("Live ended · data to 20:32:29 UTC", "ended"),
        ("Live unavailable — could not reach OpenF1.", "unreachable"),
        ("Live unavailable — no session found.", "no_session"),
        ("Live: Race has not started — begins 19:00 UTC.", "upcoming"),
        ("Live unavailable — latest session (Race) ended 21:00 UTC.", "session_ended"),
    ],
)
def test_classify_status_recognizes_every_checklist_string(status, state):
    assert classify_status(status) == state


def test_classify_status_returns_none_for_unknown_text():
    assert classify_status("Traceback (most recent call last)") is None


def test_classify_status_rejects_a_known_string_with_trailing_text():
    assert classify_status("Live unavailable — no session found. Extra") is None


def test_retry_count_reads_the_suffix_number():
    assert retry_count("Live · data to 20:32:29 UTC · retrying (3)") == 3
    assert retry_count("Live · data to 20:32:29 UTC") == 0


def test_data_head_resolves_the_previous_day_across_midnight():
    sampled_at = datetime(2026, 12, 5, 0, 0, 5, tzinfo=UTC)
    head = data_head("Live · data to 23:59:58 UTC", sampled_at)
    assert head == datetime(2026, 12, 4, 23, 59, 58, tzinfo=UTC)


def test_data_head_is_none_for_a_status_without_data():
    assert data_head("Live: Race — waiting for data…", T0) is None


# --- discovery --------------------------------------------------------------


def test_discovery_check_passes_when_streams_use_the_numeric_key():
    check = check_discovery([discovery(0), http(10), http(11, "/v1/laps")])
    assert check.verdict == "pass"
    assert "11429" in check.evidence


def test_discovery_check_fails_when_a_stream_request_uses_latest():
    check = check_discovery([discovery(0), http(10, "/v1/drivers", "session_key=latest")])
    assert check.verdict == "fail"
    assert "/v1/drivers" in check.evidence


def test_discovery_check_fails_when_the_run_does_not_start_with_latest_discovery():
    check = check_discovery([http(0, "/v1/sessions", "session_key=11429"), http(10)])
    assert check.verdict == "fail"
    assert "latest" in check.evidence


def test_discovery_check_ignores_watch_requests_and_the_token_request():
    records = [
        discovery(-60, phase="watch"),
        http(0, "/token", "", method="POST"),
        discovery(1),
        http(10),
    ]
    assert check_discovery(records).verdict == "pass"


def test_discovery_check_is_not_observed_without_stream_requests():
    assert check_discovery([discovery(0)]).verdict == "not_observed"


# --- cadence and rate limits ------------------------------------------------


def test_cadence_check_fails_above_the_documented_minute_limit():
    records = [http(i * 1.5) for i in range(38)]  # 38 requests inside 57 s
    minute, second = check_cadence(records, FREE_LIMITS)
    assert minute.verdict == "fail"
    assert "38" in minute.evidence
    assert "30" in minute.evidence
    assert second.verdict == "pass"


def test_cadence_check_passes_for_the_same_load_on_the_sponsor_tier():
    records = [http(i * 1.5) for i in range(38)]
    minute, _second = check_cadence(records, SPONSOR_LIMITS)
    assert minute.verdict == "pass"


def test_cadence_check_fails_above_the_documented_second_limit():
    records = [http(0.0), http(0.1), http(0.2), http(0.3)]
    _minute, second = check_cadence(records, FREE_LIMITS)
    assert second.verdict == "fail"


def test_cadence_check_ignores_watch_and_injected_requests():
    records = [http(i * 1.0, phase="watch") for i in range(40)]
    records += [http(i * 1.0, injected=True, status=None, error="ConnectError") for i in range(40)]
    records += [http(100.0)]
    minute, _second = check_cadence(records, FREE_LIMITS)
    assert minute.verdict == "pass"
    assert minute.evidence.startswith("1 app request")


def test_cadence_check_is_not_observed_without_app_requests():
    minute, second = check_cadence([http(0, phase="watch")], FREE_LIMITS)
    assert minute.verdict == "not_observed"
    assert second.verdict == "not_observed"


def test_rate_limited_check_fails_on_http_429():
    check = check_rate_limited([http(0), http(1, status=429), http(2, status=429)])
    assert check.verdict == "fail"
    assert "2" in check.evidence


def test_rate_limited_check_passes_without_429():
    assert check_rate_limited([http(0)]).verdict == "pass"


def test_rate_limited_check_is_not_observed_without_requests():
    assert check_rate_limited([]).verdict == "not_observed"


# --- access -----------------------------------------------------------------


def test_access_check_fails_on_401_and_quotes_the_server_detail():
    records = [
        discovery(0, status=401, detail="Live session in progress", phase="watch"),
        discovery(60, status=401, detail="Live session in progress", phase="watch"),
    ]
    check = check_access(records)
    assert check.verdict == "fail"
    assert "401" in check.evidence
    assert "Live session in progress" in check.evidence
    assert at(0) in check.evidence
    assert at(60) in check.evidence


def test_access_check_passes_when_no_request_was_denied():
    assert check_access([http(0)]).verdict == "pass"


# --- what the screen showed --------------------------------------------------


def test_status_vocabulary_check_fails_on_an_unknown_status():
    check = check_status_vocabulary([ticking(10), sample(20, "Something nobody specified")])
    assert check.verdict == "fail"
    assert "Something nobody specified" in check.evidence


def test_status_vocabulary_check_passes_for_known_strings():
    assert check_status_vocabulary([sample(0, "Connecting to live session…"), ticking(20)]).verdict == "pass"


def test_status_vocabulary_check_is_not_observed_without_samples():
    assert check_status_vocabulary([http(0)]).verdict == "not_observed"


def test_live_data_check_passes_once_a_data_bearing_status_appears():
    assert check_live_data([sample(0, "Live: Race — waiting for data…"), ticking(20)]).verdict == "pass"


def test_live_data_check_fails_when_the_app_ran_without_data():
    check = check_live_data([sample(0, "Live unavailable — could not reach OpenF1.")])
    assert check.verdict == "fail"
    assert "could not reach OpenF1" in check.evidence


def test_live_data_check_does_not_count_the_ended_status_as_data():
    check = check_live_data([sample(0, "Live ended · data to 09:30:00 UTC")])
    assert check.verdict == "fail"


def test_live_data_check_fails_when_data_arrived_but_the_table_stayed_empty():
    check = check_live_data([ticking(20, table_shown=False, table_rows=0)])
    assert check.verdict == "fail"
    assert "table" in check.evidence


@pytest.mark.parametrize(
    "status",
    [
        "Live: Race has not started — begins 19:00 UTC.",
        "Live unavailable — latest session (Race) ended 21:00 UTC.",
    ],
)
def test_live_data_check_is_not_observed_when_the_app_reported_no_open_session(status):
    check = check_live_data([sample(0, "Connecting to live session…"), sample(5, status)])
    assert check.verdict == "not_observed"
    assert status in check.evidence


def test_live_data_check_fails_when_the_app_waited_for_data_that_never_came():
    check = check_live_data([sample(0, "Live: Race — waiting for data…")])
    assert check.verdict == "fail"


def test_live_data_check_is_not_observed_without_samples():
    assert check_live_data([]).verdict == "not_observed"


def test_data_lag_check_passes_when_the_median_lag_is_small():
    samples = [ticking(60, 3.0), ticking(70, 4.0), ticking(80, 5.0)]
    check = check_data_lag(samples, T0, SESSION_END, max_median_lag_s=120.0)
    assert check.verdict == "pass"
    assert "median 4 s" in check.evidence


def test_data_lag_check_fails_when_the_median_lag_exceeds_the_threshold():
    samples = [ticking(600, 300.0), ticking(610, 310.0), ticking(620, 320.0)]
    check = check_data_lag(samples, T0, SESSION_END, max_median_lag_s=120.0)
    assert check.verdict == "fail"


def test_data_lag_check_uses_only_samples_inside_the_session_window():
    after_end = 3600 + 1800  # 30 minutes after the session ended
    check = check_data_lag([ticking(after_end, 1800.0)], T0, SESSION_END, max_median_lag_s=120.0)
    assert check.verdict == "not_observed"


def test_data_lag_check_ignores_heartbeat_samples():
    samples = [ticking(60, 3.0), ticking(90, 33.0, changed=False), ticking(120, 63.0, changed=False)]
    check = check_data_lag(samples, T0, SESSION_END, max_median_lag_s=10.0)
    assert check.verdict == "pass"


def test_data_lag_check_is_not_observed_without_session_times():
    assert check_data_lag([ticking(60)], None, None, max_median_lag_s=120.0).verdict == "not_observed"


def test_unexplained_retry_check_fails_without_a_failed_request():
    records = [http(95), http(96, status=404), ticking(100, suffix=" · retrying (1)")]
    check = check_unexplained_retry(records, window_s=45.0)
    assert check.verdict == "fail"
    assert at(100) in check.evidence


def test_unexplained_retry_check_passes_when_a_request_failed_just_before():
    records = [http(95, status=500), ticking(100, suffix=" · retrying (1)")]
    assert check_unexplained_retry(records, window_s=45.0).verdict == "pass"


def test_unexplained_retry_check_counts_a_transport_error_as_a_failed_request():
    records = [http(95, status=None, error="ConnectError"), ticking(100, suffix=" · retrying (1)")]
    assert check_unexplained_retry(records, window_s=45.0).verdict == "pass"


def test_unexplained_retry_check_ignores_a_failure_older_than_the_window():
    records = [http(10, status=500), ticking(100, suffix=" · retrying (1)")]
    assert check_unexplained_retry(records, window_s=45.0).verdict == "fail"


def test_unexplained_retry_check_passes_when_no_retry_was_shown():
    check = check_unexplained_retry([http(95), ticking(100)], window_s=45.0)
    assert check.verdict == "pass"
    assert check.evidence.startswith("no retry status was shown")
    assert "each after a failed request" not in check.evidence


def test_map_check_passes_and_reports_the_delay_to_the_first_map():
    check = check_map([ticking(20), ticking(200, map_shown=True)])
    assert check.verdict == "pass"
    assert "180 s" in check.evidence


def test_map_check_is_not_observed_when_the_map_never_showed():
    assert check_map([ticking(20)]).verdict == "not_observed"


def test_map_caption_check_passes_when_the_caption_names_the_session_circuit():
    records = [discovery(0), ticking(200, map_shown=True, map_caption="Yas Marina Circuit · 09:33:18 UTC")]
    assert check_map_caption(records).verdict == "pass"


def test_map_caption_check_fails_when_the_caption_names_another_circuit():
    records = [discovery(0), ticking(200, map_shown=True, map_caption="Montreal · 09:33:18 UTC")]
    check = check_map_caption(records)
    assert check.verdict == "fail"
    assert "Montreal" in check.evidence
    assert "Yas Marina Circuit" in check.evidence


def test_map_caption_check_is_not_observed_when_the_map_never_showed():
    assert check_map_caption([discovery(0), ticking(20)]).verdict == "not_observed"


# --- drills and crashes -----------------------------------------------------


def drill(*during_and_after: dict[str, Any]) -> list[dict[str, Any]]:
    """An outage from +100 s to +145 s with healthy data before it and one request that met the outage."""
    injected = http(110, status=None, error="ConnectError", injected=True)
    return [ticking(90), event(100, "outage_start"), injected, event(145, "outage_end"), *during_and_after]


def test_outage_drill_passes_on_retry_then_recovery():
    check = check_outage_drill(drill(ticking(120, suffix=" · retrying (1)"), ticking(170)))
    assert check.verdict == "pass"
    assert "25 s" in check.evidence


def test_outage_drill_fails_without_recovery():
    records = drill(ticking(120, suffix=" · retrying (1)"), ticking(170, suffix=" · retrying (5)"))
    check = check_outage_drill(records)
    assert check.verdict == "fail"
    assert "recover" in check.evidence


def test_outage_drill_fails_when_the_app_never_showed_a_retry():
    check = check_outage_drill(drill(ticking(120), ticking(170)))
    assert check.verdict == "fail"
    assert "retry" in check.evidence


def test_outage_drill_fails_when_the_table_disappeared_during_the_outage():
    records = drill(ticking(120, suffix=" · retrying (1)", table_shown=False), ticking(170))
    check = check_outage_drill(records)
    assert check.verdict == "fail"
    assert "table" in check.evidence


def test_outage_drill_is_not_observed_when_no_outage_was_injected():
    assert check_outage_drill([ticking(10)]).verdict == "not_observed"


def test_outage_drill_is_not_observed_when_the_app_had_no_data_before_the_outage():
    records = [event(100, "outage_start"), event(145, "outage_end"), ticking(170)]
    assert check_outage_drill(records).verdict == "not_observed"


def test_outage_drill_is_not_observed_when_the_run_stopped_inside_the_outage():
    records = [ticking(90), event(100, "outage_start"), ticking(120, suffix=" · retrying (1)")]
    assert check_outage_drill(records).verdict == "not_observed"


def test_outage_drill_is_not_observed_when_no_request_of_the_run_met_the_outage():
    records = [ticking(90), event(100, "outage_start"), event(145, "outage_end")]
    records += [ticking(120, suffix=" · retrying (1)"), ticking(170)]
    check = check_outage_drill(records)
    assert check.verdict == "not_observed"
    assert "no request of run 1 met the outage" in check.evidence


def test_outage_drill_ignores_an_injected_request_of_another_run():
    other = http(110, status=None, error="ConnectError", injected=True, phase="run-2")
    records = [ticking(90), event(100, "outage_start"), other, event(145, "outage_end")]
    records += [ticking(120, suffix=" · retrying (1)"), ticking(170)]
    assert check_outage_drill(records).verdict == "not_observed"


def test_outage_drill_says_the_app_was_not_running_when_the_window_passed_unsampled():
    settings = {"outage_at": at(100), "outage_for": 45.0}
    records = [event(0, "probe_start", settings=settings), ticking(200)]
    check = check_outage_drill(records)
    assert check.verdict == "not_observed"
    assert "not running in the outage window" in check.evidence


def test_crash_check_fails_on_a_run_error_event():
    check = check_crash([event(0, "run_start"), event(5, "run_error", error="KeyError: 'date'")])
    assert check.verdict == "fail"
    assert "KeyError" in check.evidence


def test_crash_check_passes_for_a_clean_run():
    assert check_crash([event(0, "run_start"), event(50, "run_end")]).verdict == "pass"


def test_crash_check_is_not_observed_when_the_app_never_ran():
    assert check_crash([watch(0, "ended")]).verdict == "not_observed"


# --- whole-ledger analysis --------------------------------------------------


BUILD = {"version": "0.3.0", "commit": "0123456789abcdef0123456789abcdef01234567", "dirty": False}


def probe_start(build: Any = BUILD, **settings: Any) -> dict[str, Any]:
    """The first ledger event: the expected session, the drills asked for, and the build."""
    shown = {"session": 11429, "outage_at": None, "outage_for": None, "rejoin_at": None, **settings}
    return event(-600, "probe_start", run=0, settings=shown, build=build)


def healthy_ledger() -> list[dict[str, Any]]:
    """A validated run: the expected session, data on screen for 65 % of the window, no drill asked for."""
    records: list[dict[str, Any]] = [
        probe_start(),
        watch(-600, "open", session_key=11429),
        discovery(-600, phase="watch"),
        event(-590, "run_start"),
        discovery(-590),
        sample(-589, "Connecting to live session…", table_shown=False, table_rows=0),
    ]
    for tick in range(8):
        base = 60 + tick * 15
        records += [http(base + i * 0.5, f"/v1/{name}") for i, name in enumerate(("position", "laps", "pit"))]
        records.append(ticking(base + 5))
    records += [ticking(second, changed=False) for second in range(200, 2401, 30)]
    records.append(event(2410, "run_end", return_code=None))
    return records


def test_analyze_returns_exit_code_0_for_a_healthy_run():
    summary = analyze(healthy_ledger(), FREE_LIMITS, T0, SESSION_END)
    assert summary.exit_code == 0
    assert [check.check_id for check in summary.checks if check.verdict == "fail"] == []


def test_analyze_returns_exit_code_1_when_any_check_fails():
    records = healthy_ledger()
    records.append(http(200, status=429))
    summary = analyze(records, FREE_LIMITS, T0, SESSION_END)
    assert summary.exit_code == 1


def test_analyze_returns_exit_code_3_when_no_live_window_was_seen():
    records = [watch(0, "ended", session_key=11428), discovery(0, phase="watch")]
    summary = analyze(records, FREE_LIMITS, None, None)
    assert summary.exit_code == 3


REFUSED_TEXT = (
    "Live unavailable — OpenF1 refused access (HTTP 401). "
    "Live data needs an OpenF1 subscription: set OPENF1_USERNAME and OPENF1_PASSWORD."
)


def refused_run(status_text: str) -> list[dict[str, Any]]:
    return [
        watch(0, "denied", http_status=401),
        discovery(0, phase="watch", status=401, detail="Live session in progress"),
        event(1, "run_start"),
        discovery(1, status=401, detail="Live session in progress"),
        sample(2, status_text),
        event(3, "run_end"),
    ]


def test_analyze_returns_exit_code_4_when_access_was_denied_and_no_window_opened():
    summary = analyze(refused_run(REFUSED_TEXT), FREE_LIMITS, T0, SESSION_END)
    assert summary.exit_code == 4


def test_analyze_returns_exit_code_1_when_a_refused_run_shows_the_connection_failure_text():
    summary = analyze(refused_run("Live unavailable — could not reach OpenF1."), FREE_LIMITS, T0, SESSION_END)
    assert summary.exit_code == 1
    assert next(c for c in summary.checks if c.check_id == "refusal_text").verdict == "fail"


def test_analyze_returns_exit_code_5_when_openf1_was_unreachable_throughout():
    records = [
        watch(0, "unreachable"),
        discovery(0, phase="watch", status=None, error="ConnectError"),
        watch(60, "unreachable"),
        discovery(60, phase="watch", status=None, error="ConnectError"),
    ]
    summary = analyze(records, FREE_LIMITS, None, None)
    assert summary.exit_code == 5


def test_analyze_counts_requests_by_status_and_watch_outcomes():
    summary = analyze(healthy_ledger(), FREE_LIMITS, T0, SESSION_END)
    assert summary.stats["requests_total"] == 26
    assert summary.stats["requests_by_status"] == {"200": 26}
    assert summary.stats["watch_outcomes"] == {"open": 1}
    assert summary.stats["statuses_seen"][0]["status"] == "Connecting to live session…"


def test_analyze_groups_ticking_statuses_under_one_normalized_string():
    summary = analyze(healthy_ledger(), FREE_LIMITS, T0, SESSION_END)
    assert [entry["status"] for entry in summary.stats["statuses_seen"]] == [
        "Connecting to live session…",
        "Live · data to HH:MM:SS UTC",
    ]
    assert summary.stats["statuses_seen"][1]["samples"] == 82


def test_render_markdown_lists_every_check_with_its_verdict():
    summary = analyze(healthy_ledger(), FREE_LIMITS, T0, SESSION_END)
    text = render_markdown(summary, title="Practice 1 (11429)")
    assert text.startswith("# Live probe report — Practice 1 (11429)")
    for check in summary.checks:
        assert check.title in text
        assert f"| {check.verdict} |" in text
    assert "exit code 0" in text
