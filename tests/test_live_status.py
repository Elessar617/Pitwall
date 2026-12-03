# ruff: noqa: RUF001  (pinned status literals contain the multiplication sign)

import pytest

from pitwall.openf1.errors import OpenF1AccessDeniedError, OpenF1LoginError
from pitwall.screens import live_status

ANON = (
    "Live unavailable — OpenF1 refused access (HTTP {n}). "
    "Live data needs an OpenF1 subscription: set OPENF1_USERNAME and OPENF1_PASSWORD."
)
AUTH = "Live unavailable — OpenF1 refused access (HTTP {n}). Check that the account has an OpenF1 subscription."


@pytest.mark.parametrize("n", [401, 403])
def test_refused_without_a_login_names_the_subscription_and_both_variables(n):
    assert live_status.refused_status(n, has_credentials=False) == ANON.format(n=n)


@pytest.mark.parametrize("n", [401, 403])
def test_refused_with_a_login_asks_to_check_the_subscription(n):
    assert live_status.refused_status(n, has_credentials=True) == AUTH.format(n=n)


@pytest.mark.parametrize("n", [400, 401, 403, 422])
def test_a_rejected_login_asks_to_check_the_two_variables(n):
    assert live_status.login_failed_status(OpenF1LoginError(n)) == (
        f"Live unavailable — OpenF1 login failed (HTTP {n}). Check OPENF1_USERNAME and OPENF1_PASSWORD."
    )


@pytest.mark.parametrize("n", [200, 429, 500, 503])
def test_a_login_failure_that_is_not_a_rejection_has_no_hint(n):
    assert live_status.login_failed_status(OpenF1LoginError(n)) == f"Live unavailable — OpenF1 login failed (HTTP {n})."


@pytest.mark.parametrize("n", [401, 403])
def test_stop_after_a_refusal_names_the_status(n):
    assert live_status.stopped_status(OpenF1AccessDeniedError(n)) == f"Live stopped — OpenF1 refused access (HTTP {n})."


def test_stop_after_a_rejected_login_names_the_login():
    assert live_status.stopped_status(OpenF1LoginError(401)) == "Live stopped — OpenF1 login failed (HTTP 401)."


def test_discovery_status_picks_the_text_for_the_error_kind():
    assert live_status.discovery_status(OpenF1AccessDeniedError(403), has_credentials=False) == ANON.format(n=403)
    assert live_status.discovery_status(OpenF1AccessDeniedError(403), has_credentials=True) == AUTH.format(n=403)
    assert live_status.discovery_status(OpenF1LoginError(500), has_credentials=True) == (
        "Live unavailable — OpenF1 login failed (HTTP 500)."
    )


@pytest.mark.parametrize(
    ("status_base", "label", "expected"),
    [
        ("Live · data to 20:32:29 UTC", "Silverstone", "Silverstone · 20:32:29 UTC"),
        ("Live · data to 20:32:29 UTC · retrying (2)", None, "20:32:29 UTC"),
        ("Replay ×60 · 20:30:00 UTC", "Montreal", "Montreal · 20:30:00 UTC"),
        ("Live · data to 20:32:29 UTC", "", "20:32:29 UTC"),
        ("Live: Race — waiting for data…", "Silverstone", ""),
        ("", "Silverstone", ""),
    ],
)
def test_map_caption_joins_label_and_data_time(status_base, label, expected):
    assert live_status.map_caption(status_base, label) == expected
