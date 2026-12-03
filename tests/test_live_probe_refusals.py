"""Behavior tests for what counts as a refusal by OpenF1 and how a refusal shows on screen."""

from typing import Any

import pytest
from live_probe_checks import FREE_LIMITS, analyze, check_access, check_refusal_text
from test_live_probe_checks import SESSION_END, T0, at, discovery, event, healthy_ledger, http, sample, watch

UNREACHABLE = "Live unavailable — could not reach OpenF1."
REFUSED = (
    "Live unavailable — OpenF1 refused access (HTTP 401). "
    "Live data needs an OpenF1 subscription: set OPENF1_USERNAME and OPENF1_PASSWORD."
)
TOKEN = "/v1/token"  # noqa: S105 - a URL path, not a secret


def token(seconds: float, **over: Any) -> dict[str, Any]:
    """The client's login request."""
    return http(seconds, TOKEN, "", method="POST", **over)


def renewed_401(start: float, path: str = "/v1/laps") -> list[dict[str, Any]]:
    """A 401 for an old token, one token renewal, and the good second try."""
    return [http(start, path, status=401), token(start + 1), http(start + 2, path)]


# --- check_access: a 401 that a token renewal resolves ----------------------


def test_access_passes_when_a_401_is_followed_by_a_token_renewal_and_a_good_answer():
    check = check_access(renewed_401(0))
    assert check.verdict == "pass"
    assert check.evidence == (
        "0 of 3 requests were refused; 1 HTTP 401 answer was followed by a token renewal and a good answer"
    )


def test_access_passes_when_the_second_try_gets_a_404():
    records = [http(0, status=401), token(1), http(2, status=404)]
    assert check_access(records).verdict == "pass"


def test_access_counts_two_renewed_401_answers_after_one_renewal():
    records = [
        http(0, "/v1/laps", status=401),
        http(0.5, "/v1/pit", status=401),
        token(1),
        http(2, "/v1/laps"),
        http(2.5, "/v1/pit"),
    ]
    check = check_access(records)
    assert check.verdict == "pass"
    assert "2 HTTP 401 answers were followed by a token renewal and a good answer" in check.evidence


def test_access_keeps_the_plain_pass_text_when_no_401_was_renewed():
    check = check_access([http(0), http(1)])
    assert check.verdict == "pass"
    assert check.evidence == "0 of 2 requests were refused"


def test_access_fails_when_the_second_try_gets_a_401_again():
    records = [http(0, status=401), token(1), http(2, status=401)]
    check = check_access(records)
    assert check.verdict == "fail"
    assert check.evidence.startswith("2 requests refused with HTTP 401 from ")


def test_access_fails_when_a_401_has_no_token_request_even_if_a_later_poll_works():
    records = [http(0, status=401), http(30)]
    assert check_access(records).verdict == "fail"


def test_access_counts_a_401_on_the_token_path_as_a_refusal():
    records = [http(0, status=401), token(1, status=401), http(2)]
    check = check_access(records)
    assert check.verdict == "fail"
    assert check.evidence.startswith("2 requests refused with HTTP 401 from ")


def test_access_never_renews_a_401_on_the_token_path_even_if_the_login_works_later():
    records = [token(0, status=401), http(1, TOKEN, "retry=1", method="POST"), token(2)]
    check = check_access(records)
    assert check.verdict == "fail"
    assert check.evidence.startswith("1 request refused with HTTP 401 from ")


def test_access_fails_for_a_403_even_with_a_token_renewal_and_a_good_answer():
    records = [http(0, status=403), token(1), http(2)]
    check = check_access(records)
    assert check.verdict == "fail"
    assert check.evidence.startswith("1 request refused with HTTP 403 from ")


def test_access_fails_when_the_second_try_asks_for_a_different_query():
    records = [http(0, status=401), token(1), http(2, query="session_key=11430")]
    assert check_access(records).verdict == "fail"


def test_access_fails_when_the_second_try_uses_a_different_method():
    records = [http(0, status=401), token(1), http(2, method="POST")]
    assert check_access(records).verdict == "fail"


def test_access_fails_when_the_second_try_uses_a_different_path():
    records = [http(0, "/v1/laps", status=401), token(1), http(2, "/v1/pit")]
    assert check_access(records).verdict == "fail"


def test_access_fails_when_the_token_renewal_is_in_another_phase():
    records = [http(0, status=401), token(1, phase="watch"), http(2)]
    assert check_access(records).verdict == "fail"


def test_access_fails_when_the_second_try_is_in_another_phase():
    records = [http(0, status=401), token(1), http(2, phase="run-2")]
    assert check_access(records).verdict == "fail"


def test_access_fails_when_the_token_renewal_came_before_the_401():
    records = [token(0), http(1, status=401), http(2)]
    assert check_access(records).verdict == "fail"


def test_access_fails_when_the_token_renewal_came_after_the_second_try():
    records = [http(0, status=401), http(1), token(2)]
    assert check_access(records).verdict == "fail"


def test_access_fails_when_the_second_try_got_no_answer():
    records = [http(0, status=401), token(1), http(2, status=None, elapsed_ms=None)]
    assert check_access(records).verdict == "fail"


@pytest.mark.parametrize("token_status", [401, 500, None])
def test_access_fails_when_the_token_request_did_not_get_a_200(token_status):
    records = [http(0, "/v1/laps", status=401), token(1, status=token_status), http(2, "/v1/laps")]
    assert check_access(records).verdict == "fail"


@pytest.mark.parametrize("second_status", [500, 429, 401, 403, None])
def test_access_fails_when_the_second_try_gets_a_bad_answer(second_status):
    records = [http(0, status=401), token(1), http(2, status=second_status)]
    assert check_access(records).verdict == "fail"


def test_access_judges_a_ledger_in_time_order_whatever_the_list_order():
    records = renewed_401(0)
    assert check_access(list(reversed(records))).verdict == "pass"
    assert check_access([records[2], records[0], records[1]]).verdict == "pass"
    broken = [http(0, status=401), http(1), token(2)]
    assert check_access(list(reversed(broken))).verdict == "fail"


def test_access_takes_the_first_later_request_with_the_same_key_as_the_second_try():
    records = [http(0, status=401), token(1), http(2, status=500), http(3)]
    assert check_access(records).verdict == "fail"


def test_access_does_not_let_one_renewal_cover_a_later_401_that_has_no_renewal():
    records = [*renewed_401(0), http(10, "/v1/pit", status=401), http(11, "/v1/pit")]
    check = check_access(records)
    assert check.verdict == "fail"
    assert check.evidence.startswith("1 request refused with HTTP 401 from ")


def test_analyze_keeps_exit_code_0_for_a_healthy_run_with_a_renewed_401():
    records = [*healthy_ledger(), *renewed_401(1000)]
    summary = analyze(records, FREE_LIMITS, T0, SESSION_END)
    assert summary.exit_code == 0
    assert next(c for c in summary.checks if c.check_id == "access").verdict == "pass"


# --- check_refusal_text: a refusal must not show as a connection failure -----


def refused_run(text: str) -> list[dict[str, Any]]:
    """A run whose every request got HTTP 401, with no token request, and one status sample."""
    return [
        watch(0, "denied", http_status=401),
        discovery(0, phase="watch", status=401, detail="Live session in progress"),
        event(1, "run_start"),
        discovery(1, status=401, detail="Live session in progress"),
        sample(2, text),
        event(3, "run_end"),
    ]


def verdict_of(records: list[dict[str, Any]]) -> str:
    return check_refusal_text(records).verdict


def test_refusal_text_fails_when_a_refused_run_shows_the_connection_failure_text():
    records = refused_run(UNREACHABLE)
    check = check_refusal_text(records)
    assert check.check_id == "refusal_text"
    assert check.title == "A refusal does not show as a connection failure"
    assert check.verdict == "fail"
    assert "run 1" in check.evidence
    assert "HTTP 401" in check.evidence
    assert analyze(records, FREE_LIMITS, T0, SESSION_END).exit_code == 1


def test_refusal_text_passes_when_a_refused_run_shows_the_refusal_text_and_exit_code_is_4():
    records = refused_run(REFUSED)
    check = check_refusal_text(records)
    assert check.verdict == "pass"
    assert "1 request" in check.evidence
    assert analyze(records, FREE_LIMITS, T0, SESSION_END).exit_code == 4


def test_refusal_text_names_the_first_wrong_sample_and_counts_them():
    records = [*refused_run(UNREACHABLE), sample(5, UNREACHABLE), sample(6, UNREACHABLE)]
    check = check_refusal_text(records)
    assert check.verdict == "fail"
    assert at(2) in check.evidence
    assert "3 samples" in check.evidence


def test_refusal_text_counts_the_refused_app_requests_on_a_pass():
    records = [http(1, status=403), http(2, "/v1/pit", status=403), sample(3, REFUSED)]
    check = check_refusal_text(records)
    assert check.verdict == "pass"
    assert "2 requests" in check.evidence


def test_refusal_text_passes_when_an_injected_failure_came_after_the_refusal():
    records = [
        http(1, status=401),
        http(2, status=None, elapsed_ms=None, injected=True, error="ConnectError"),
        sample(3, UNREACHABLE),
    ]
    assert verdict_of(records) == "pass"


def test_refusal_text_passes_when_the_connection_failure_is_in_a_run_with_its_own_transport_error():
    records = [
        http(1, status=401, phase="run-1"),
        http(5, status=None, elapsed_ms=None, error="ConnectError", phase="run-2"),
        sample(6, UNREACHABLE, run=2),
    ]
    assert verdict_of(records) == "pass"


def test_refusal_text_ignores_a_refusal_of_another_run_that_ended_after_the_request_of_this_run():
    records = [
        http(5, status=None, elapsed_ms=None, error="ConnectError", phase="run-2"),
        http(10, status=401, phase="run-1"),
        sample(12, UNREACHABLE, run=2),
    ]
    assert verdict_of(records) == "pass"


def test_refusal_text_ignores_a_refusal_of_another_run_when_this_run_sent_nothing():
    records = [http(1, status=401, phase="run-1"), sample(5, UNREACHABLE, run=2)]
    assert verdict_of(records) == "pass"


def test_refusal_text_ignores_a_sample_from_before_the_refused_request_ended():
    records = [http(10, status=401, elapsed_ms=5000.0), sample(12, UNREACHABLE)]
    assert verdict_of(records) == "pass"


def test_refusal_text_fails_for_a_sample_just_after_the_refused_request_ended():
    records = [http(10, status=401, elapsed_ms=5000.0), sample(15.5, UNREACHABLE)]
    assert verdict_of(records) == "fail"


def test_refusal_text_fails_for_a_sample_at_the_exact_end_time_of_the_refused_request():
    records = [http(10, status=401, elapsed_ms=5000.0), sample(15, UNREACHABLE)]
    assert verdict_of(records) == "fail"


def test_refusal_text_takes_the_request_that_ended_last_even_if_it_was_sent_first():
    records = [
        http(10, status=401, elapsed_ms=1000.0),
        http(10.5, "/v1/pit", status=None, elapsed_ms=None, error="ConnectError"),
        sample(12, UNREACHABLE),
    ]
    assert verdict_of(records) == "fail"


def test_refusal_text_passes_when_a_slow_transport_error_ended_after_the_refusal():
    records = [
        http(10, status=None, elapsed_ms=1500.0, error="ReadTimeout"),
        http(11, status=401, elapsed_ms=100.0),
        sample(12, UNREACHABLE),
    ]
    assert verdict_of(records) == "pass"


def test_refusal_text_is_not_observed_when_the_only_401_was_renewed():
    records = [*renewed_401(0), sample(10, UNREACHABLE)]
    check = check_refusal_text(records)
    assert check.verdict == "not_observed"
    assert check.evidence == "OpenF1 refused no request of the app"


def test_refusal_text_is_not_observed_when_only_the_watch_phase_got_a_401():
    records = [http(0, status=401, phase="watch"), sample(10, UNREACHABLE)]
    assert verdict_of(records) == "not_observed"


def test_refusal_text_is_not_observed_when_only_an_injected_record_looks_refused():
    records = [http(0, status=401, injected=True), sample(10, UNREACHABLE)]
    assert verdict_of(records) == "not_observed"


def test_refusal_text_passes_when_an_http_500_is_the_last_request_before_the_sample():
    records = [http(1, status=401), http(2, status=500), sample(3, UNREACHABLE)]
    assert verdict_of(records) == "pass"


def test_refusal_text_does_not_flag_other_states_after_a_refusal():
    records = [http(1, status=401), sample(3, "Live unavailable — no session found.")]
    assert verdict_of(records) == "pass"


def test_exit_code_is_1_when_the_app_raised_in_a_refused_run_with_no_data():
    records = [*refused_run(REFUSED), event(2.5, "run_error", error="Boom")]
    assert analyze(records, FREE_LIMITS, T0, SESSION_END).exit_code == 1


def test_exit_code_is_1_when_a_refused_run_ended_with_a_bad_return_code():
    records = [*refused_run(REFUSED)[:-1], event(3, "run_end", return_code=1)]
    assert analyze(records, FREE_LIMITS, T0, SESSION_END).exit_code == 1


def test_exit_code_stays_70_for_a_probe_error_in_a_refused_run_with_the_wrong_text():
    records = [*refused_run(UNREACHABLE), event(2.5, "probe_error", error="Bug")]
    assert analyze(records, FREE_LIMITS, T0, SESSION_END).exit_code == 70


def test_analyze_runs_the_refusal_text_check_right_after_the_access_check():
    ids = [check.check_id for check in analyze(healthy_ledger(), FREE_LIMITS, T0, SESSION_END).checks]
    assert ids.index("refusal_text") == ids.index("access") + 1
