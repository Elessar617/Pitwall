"""Behavior tests for what counts as a refusal by OpenF1 and how a refusal shows on screen."""

from typing import Any

import pytest
from live_probe_checks import FREE_LIMITS, analyze, check_access
from test_live_probe_checks import SESSION_END, T0, healthy_ledger, http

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
