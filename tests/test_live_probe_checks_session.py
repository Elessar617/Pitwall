"""Behavior tests for the live-probe checks on a whole session: expected session, coverage, rejoin, crash, record limit, lag."""

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from live_probe_checks import (
    EXIT_INTERNAL,
    EXIT_MEANINGS,
    check_coverage,
    check_crash,
    check_data_lag,
    check_discovery,
    check_outage_drill,
    check_record_limit,
    check_rejoin,
    check_session,
    data_head,
    is_token_path,
)
from test_live_probe_checks import (
    SESSION_END,
    SESSION_META,
    T0,
    discovery,
    drill,
    event,
    http,
    probe_start,
    sample,
    ticking,
)

# --- C1: the internal-error exit code ---------------------------------------


def test_exit_internal_is_70_and_documented():
    import live_probe_checks

    assert EXIT_INTERNAL == 70
    assert EXIT_MEANINGS[70] == "internal error in the probe"
    assert "70" in (live_probe_checks.__doc__ or "")


# --- C2: the session check --------------------------------------------------


def session_answer(seconds: float, key: int, **over: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {"records": 1, "session": {**SESSION_META, "session_key": key}, **over}
    return http(seconds, "/v1/sessions", "session_key=latest", **fields)


def test_session_check_passes_when_every_answer_names_the_expected_key():
    records = [probe_start(session=11429), session_answer(1, 11429), session_answer(500, 11429)]
    assert check_session(records).verdict == "pass"


def test_session_check_fails_and_names_both_keys_when_an_answer_differs():
    records = [probe_start(session=11429), session_answer(1, 11429), session_answer(500, 11430)]
    check = check_session(records)
    assert check.verdict == "fail"
    assert "11429" in check.evidence
    assert "11430" in check.evidence


def test_session_check_is_not_observed_without_an_expected_key():
    assert check_session([probe_start(session=None), session_answer(1, 11429)]).verdict == "not_observed"
    assert check_session([session_answer(1, 11429)]).verdict == "not_observed"


def test_session_check_is_not_observed_when_no_run_answer_carries_a_session():
    records = [probe_start(), session_answer(1, 11430, phase="watch"), session_answer(2, 11430, status=500)]
    assert check_session(records).verdict == "not_observed"


# --- C3: coverage of the session window -------------------------------------


def window_samples(first: int, last: int, step: int = 30, **over: Any) -> list[dict[str, Any]]:
    return [ticking(second, **over) for second in range(first, last + 1, step)]


def test_coverage_check_passes_when_data_was_on_screen_for_most_of_the_window():
    check = check_coverage(window_samples(0, 2400), T0, SESSION_END)
    assert check.verdict == "pass"
    assert "67%" in check.evidence


def test_coverage_check_is_not_observed_below_the_minimum_and_never_fails():
    check = check_coverage(window_samples(0, 1800), T0, SESSION_END)
    assert check.verdict == "not_observed"
    assert "50%" in check.evidence
    assert "60%" in check.evidence


def test_coverage_check_skips_a_gap_longer_than_the_sample_limit():
    records = [*window_samples(0, 600), *window_samples(1500, 3600)]  # a 900 s hole
    check = check_coverage(records, T0, SESSION_END)
    assert check.verdict == "pass"
    assert "58%" not in check.evidence
    assert "75%" in check.evidence


def test_coverage_check_counts_only_gaps_between_samples_of_the_same_run():
    records = [*window_samples(0, 1200), *window_samples(1230, 3600, run=2)]
    check = check_coverage(records, T0, SESSION_END)
    assert "100%" not in check.evidence
    assert check.verdict == "pass"
    assert "99%" in check.evidence


def test_coverage_check_ignores_samples_outside_the_window():
    records = window_samples(-1800, -30) + window_samples(3700, 5400)
    assert check_coverage(records, T0, SESSION_END).verdict == "not_observed"


def test_coverage_check_needs_both_samples_of_a_gap_to_be_ticking():
    records = [ticking(0), sample(30, "Live: Race — waiting for data…"), ticking(60)]
    assert check_coverage(records, T0, SESSION_END).verdict == "not_observed"


def test_coverage_check_is_not_observed_when_the_window_is_unknown():
    assert check_coverage(window_samples(0, 3600), None, None).verdict == "not_observed"


# --- C4: the rejoin check ---------------------------------------------------


def rejoin_run(first_tick: float | None) -> list[dict[str, Any]]:
    records = [
        event(100, "run_end", reason="rejoin", run=1),
        event(110, "run_start", run=2),
    ]
    if first_tick is not None:
        records.append(ticking(first_tick, run=2))
    return records


def test_rejoin_check_is_not_observed_without_a_rejoin():
    assert check_rejoin([event(0, "run_start"), event(50, "run_end", reason="deadline")]).verdict == "not_observed"


def test_rejoin_check_passes_when_the_new_run_showed_data_within_the_limit():
    check = check_rejoin(rejoin_run(110 + 119))
    assert check.verdict == "pass"
    assert "119" in check.evidence


def test_rejoin_check_fails_when_the_new_run_showed_data_too_late():
    assert check_rejoin(rejoin_run(110 + 121)).verdict == "fail"


def test_rejoin_check_fails_when_the_new_run_never_showed_data():
    assert check_rejoin(rejoin_run(None)).verdict == "fail"


def test_rejoin_check_fails_when_no_second_run_started():
    check = check_rejoin([event(100, "run_end", reason="rejoin", run=1)])
    assert check.verdict == "fail"


def test_rejoin_check_ignores_data_shown_by_another_run():
    records = [*rejoin_run(None), ticking(150, run=1)]
    assert check_rejoin(records).verdict == "fail"


# --- C5: the outage drill must recover in the same run -----------------------


def test_outage_drill_fails_when_only_a_restarted_app_recovers():
    records = drill(ticking(120, suffix=" · retrying (1)"), ticking(170, run=2))
    check = check_outage_drill(records)
    assert check.verdict == "fail"
    assert "recover" in check.evidence


def test_outage_drill_fails_when_the_retry_came_from_another_run():
    records = drill(ticking(120, suffix=" · retrying (1)", run=2), ticking(170))
    assert check_outage_drill(records).verdict == "fail"


# --- C6: crash and record limit ---------------------------------------------


def test_crash_check_fails_when_a_run_ended_with_a_nonzero_return_code():
    check = check_crash([event(0, "run_start"), event(50, "run_end", reason="exited", return_code=2)])
    assert check.verdict == "fail"
    assert "return code 2" in check.evidence


def test_crash_check_passes_when_the_return_code_is_zero_or_absent():
    records = [event(0, "run_start"), event(50, "run_end", return_code=0), event(60, "run_end", return_code=None)]
    assert check_crash(records).verdict == "pass"


def test_crash_check_fails_on_a_probe_timeout_event():
    check = check_crash([event(0, "run_start"), event(50, "probe_timeout", run=0)])
    assert check.verdict == "fail"
    assert "timed out" in check.evidence


def test_record_limit_check_fails_when_the_ledger_filled_up():
    check = check_record_limit([event(0, "run_start"), event(9, "ledger_full", limit=100000)])
    assert check.verdict == "fail"
    assert "100000" in check.evidence


def test_record_limit_check_passes_with_the_record_count():
    check = check_record_limit([event(0, "run_start"), event(9, "run_end")])
    assert check.verdict == "pass"
    assert "2 records" in check.evidence


# --- C8: data head and lag ---------------------------------------------------


def test_data_head_uses_the_utc_date_of_a_sample_with_another_offset():
    plus_three = timezone(timedelta(hours=3))
    sampled_at = datetime(2026, 12, 5, 2, 0, 5, tzinfo=plus_three)  # 23:00:05 UTC on 4 December
    head = data_head("Live · data to 22:59:58 UTC", sampled_at)
    assert head == datetime(2026, 12, 4, 22, 59, 58, tzinfo=UTC)


def test_data_lag_check_fails_when_the_data_is_ahead_of_the_clock():
    check = check_data_lag([ticking(60, -30.0), ticking(70, -30.0)], T0, SESSION_END, max_median_lag_s=120.0)
    assert check.verdict == "fail"
    assert "clock" in check.evidence
    assert "time parsing" in check.evidence


def test_data_lag_check_tolerates_a_data_head_a_few_seconds_ahead():
    assert check_data_lag([ticking(60, -4.0)], T0, SESSION_END).verdict == "pass"


# --- token paths (P7 support) -------------------------------------------------


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/token", True),
        ("/v1/token", True),
        ("/token/", True),
        ("/Token", True),
        ("/v1/tokens", False),
        ("/v1/position", False),
        ("/mytoken/x", False),
    ],
)
def test_is_token_path_matches_a_token_segment_in_any_case(path, expected):
    assert is_token_path(path) is expected


def test_discovery_check_ignores_a_token_request_under_a_versioned_path():
    records = [discovery(0), http(1, "/v1/token", "", method="POST"), http(10)]
    assert check_discovery(records).verdict == "pass"
