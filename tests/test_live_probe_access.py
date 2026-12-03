"""Behavior tests for the probe login, shared request budget and status vocabulary (iteration 17)."""

from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import live_probe
import pytest
from live_probe import (
    TERMINAL_STATES,
    Probe,
    RequestPacer,
    _classify_error,
    _stop_reason,
    main,
    run_app,
    watch_once,
)
from live_probe_checks import EXIT_USAGE, SPONSOR_LIMITS, analyze, check_status_vocabulary, classify_status
from test_live_probe import (  # noqa: F401 - build_probe is a pytest fixture shared from the sibling module
    IN_SESSION,
    MONTREAL,
    build_probe,
    of_kind,
    openf1_handler,
)

from pitwall.openf1.auth import OpenF1Credentials
from pitwall.openf1.errors import OpenF1AccessDeniedError, OpenF1LoginError

PASSWORD = "pw-SECRET-1"  # noqa: S105 - made-up test value
TOKEN = "tok-SECRET-2"  # noqa: S105 - made-up test value
CREDS = OpenF1Credentials(username="me", password=PASSWORD)
HALF_P = "OPENF1_PASSWORD is not set, but OPENF1_USERNAME is set. Set both or neither."
HALF_U = "OPENF1_USERNAME is not set, but OPENF1_PASSWORD is set. Set both or neither."

NEW_STATUSES = {
    "Live unavailable — OpenF1 refused access (HTTP 401). Live data needs an OpenF1 subscription: "
    "set OPENF1_USERNAME and OPENF1_PASSWORD.": "refused",
    "Live unavailable — OpenF1 refused access (HTTP 403). Check that the account has an OpenF1 subscription.": "refused",
    "Live unavailable — OpenF1 login failed (HTTP 401). Check OPENF1_USERNAME and OPENF1_PASSWORD.": "login_failed",
    "Live unavailable — OpenF1 login failed (HTTP 500).": "login_failed",
    "Live stopped — OpenF1 refused access (HTTP 403).": "stopped_refused",
    "Live stopped — OpenF1 login failed (HTTP 401).": "stopped_refused",
}


def with_token_path(fake_handler):
    """Wrap a handler: the token path answers with a token, everything else goes to the handler."""
    seen: list[httpx.Request] = []

    def make(fake):
        inner = fake_handler(fake)

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            if request.method == "POST":
                return httpx.Response(200, json={"access_token": TOKEN, "expires_in": "3600"})
            return inner(request)

        return handler

    return make, seen


def test_probe_defaults_keep_every_existing_construction_valid_and_read_the_probe_clock(build_probe):  # noqa: F811 - pytest fixture shared from the sibling module
    probe = build_probe(lambda fake: lambda request: httpx.Response(200, json=[]), IN_SESSION)

    assert probe.credentials is None
    assert isinstance(probe.pacer, RequestPacer)
    assert probe.pacer.clock() == IN_SESSION.timestamp()


async def test_watch_with_a_login_posts_the_token_first_then_sends_the_bearer(build_probe, tmp_path):  # noqa: F811 - pytest fixture shared from the sibling module
    make, seen = with_token_path(lambda fake: lambda request: httpx.Response(200, json=[MONTREAL]))
    probe = build_probe(make, IN_SESSION)
    probe.credentials = CREDS

    outcome = await watch_once(probe)

    assert outcome == "open"
    assert [(r.method, r.url.path) for r in seen] == [("POST", "/token"), ("GET", "/v1/sessions")]
    assert seen[1].headers["authorization"] == f"Bearer {TOKEN}"
    http = of_kind(probe, "http")
    assert http[0]["method"] == "POST"
    assert http[0]["path"].endswith("/token")
    ledger_text = (tmp_path / "ledger.jsonl").read_text(encoding="utf-8")
    assert PASSWORD not in ledger_text
    assert TOKEN not in ledger_text
    assert "Bearer" not in ledger_text


async def test_watch_without_a_login_sends_no_post(build_probe):  # noqa: F811 - pytest fixture shared from the sibling module
    make, seen = with_token_path(lambda fake: lambda request: httpx.Response(200, json=[MONTREAL]))
    probe = build_probe(make, IN_SESSION)

    await watch_once(probe)

    assert [r.method for r in seen] == ["GET"]
    assert "authorization" not in seen[0].headers


async def test_one_pacer_holds_the_requests_of_the_watch_and_of_the_app(build_probe, excerpt_dir):  # noqa: F811 - pytest fixture shared from the sibling module
    probe = build_probe(lambda fake: openf1_handler(excerpt_dir, fake), IN_SESSION)

    await watch_once(probe)
    after_watch = len(probe.pacer.history)
    await run_app(probe, 1, IN_SESSION + timedelta(seconds=30), "deadline")

    assert after_watch == 1
    assert len(probe.pacer.history) > after_watch


async def test_the_app_run_logs_in_with_the_probe_credentials(build_probe, excerpt_dir):  # noqa: F811 - pytest fixture shared from the sibling module
    make, seen = with_token_path(lambda fake: openf1_handler(excerpt_dir, fake))
    probe = build_probe(make, IN_SESSION)
    probe.credentials = CREDS

    await run_app(probe, 1, IN_SESSION + timedelta(seconds=30), "deadline")

    assert seen[0].method == "POST"
    assert seen[1].headers["authorization"] == f"Bearer {TOKEN}"


def test_probe_accepts_credentials_and_a_pacer_as_keywords(build_probe):  # noqa: F811 - pytest fixture shared from the sibling module
    probe = build_probe(lambda fake: lambda request: httpx.Response(200, json=[]), IN_SESSION)
    pacer = RequestPacer(clock=lambda: 0.0)

    shared = Probe(
        ledger=probe.ledger,
        transport=probe.transport,
        clock=probe.clock,
        sleep=probe.sleep,
        app_factory=probe.app_factory,
        credentials=CREDS,
        pacer=pacer,
    )

    assert shared.credentials is CREDS
    assert shared.pacer is pacer


@pytest.mark.parametrize(
    ("environ", "message"),
    [({"OPENF1_USERNAME": "u"}, HALF_P), ({"OPENF1_PASSWORD": PASSWORD}, HALF_U)],
)
def test_half_a_login_exits_with_usage_before_any_request_or_folder(tmp_path, capsys, monkeypatch, environ, message):
    out_dir = tmp_path / "out"

    def never(*_args, **_kwargs):
        raise AssertionError("the probe must not start")  # noqa: TRY003 - guard against a request

    monkeypatch.setattr(live_probe, "_run", never)

    code = main(["--out-dir", str(out_dir)], environ=environ)

    assert code == EXIT_USAGE
    assert capsys.readouterr().err == f"live_probe: {message}\n"
    assert not out_dir.exists()


def test_the_environment_is_not_read_for_an_analysis(tmp_path, capsys):
    folder = tmp_path / "run"
    folder.mkdir()
    (folder / "ledger.jsonl").write_text("", encoding="utf-8")

    main(["--analyze", str(folder)], environ={"OPENF1_USERNAME": "u"})

    assert "OPENF1_" not in capsys.readouterr().err


def test_a_full_login_reaches_the_run(monkeypatch, tmp_path):
    received = []

    async def fake_run(args, credentials=None):
        received.append(credentials)
        return 0

    monkeypatch.setattr(live_probe, "_run", fake_run)

    code = main(["--out-dir", str(tmp_path)], environ={"OPENF1_USERNAME": "u", "OPENF1_PASSWORD": PASSWORD})

    assert code == 0
    assert received == [OpenF1Credentials(username="u", password=PASSWORD)]


def test_the_default_environment_is_the_process_environment(monkeypatch, tmp_path):
    received = []

    async def fake_run(args, credentials=None):
        received.append(credentials)
        return 0

    monkeypatch.setattr(live_probe, "_run", fake_run)
    monkeypatch.setenv("OPENF1_USERNAME", "proc")
    monkeypatch.setenv("OPENF1_PASSWORD", PASSWORD)

    main(["--out-dir", str(tmp_path)])

    assert received[0] is not None
    assert received[0].username == "proc"


@pytest.mark.parametrize("status", [401, 403])
def test_a_refusal_or_a_login_failure_with_a_denied_status_is_denied(status):
    assert _classify_error(OpenF1AccessDeniedError(status)) == ("denied", status)
    assert _classify_error(OpenF1LoginError(status)) == ("denied", status)
    assert _classify_error(OpenF1LoginError(500)) == ("error", 500)


@pytest.mark.parametrize(("status", "state"), list(NEW_STATUSES.items()))
def test_each_new_status_string_has_its_named_state(status, state):
    assert classify_status(status) == state


@pytest.mark.parametrize(
    "text",
    [
        "Live unavailable — OpenF1 refused access (HTTP 500). Check it.",
        "Live unavailable — OpenF1 refused access (HTTP 401).",
        "Live stopped — OpenF1 refused access (HTTP 403). Extra",
        "Live stopped — OpenF1 is down (HTTP 503).",
        "Live unavailable — OpenF1 login failed (HTTP 40).",
    ],
)
def test_close_texts_are_not_new_states(text):
    assert classify_status(text) is None


def test_the_three_new_states_are_terminal():
    assert {"refused", "login_failed", "stopped_refused"} <= TERMINAL_STATES


@pytest.mark.parametrize("status", list(NEW_STATUSES))
def test_a_new_terminal_status_stops_the_run(build_probe, status):  # noqa: F811 - pytest fixture shared from the sibling module
    probe = build_probe(lambda fake: lambda request: httpx.Response(200, json=[]), IN_SESSION)
    app: Any = SimpleNamespace(return_code=None)

    assert _stop_reason(probe, app, status, IN_SESSION) == "stopped"


def test_the_status_vocabulary_check_accepts_every_new_string():
    samples = [
        {"kind": "sample", "run": 1, "ts": IN_SESSION.isoformat(), "status": text, "changed": True}
        for text in NEW_STATUSES
    ]

    check = check_status_vocabulary(samples)

    assert check.verdict == "pass"


async def test_a_refused_run_stops_early_and_still_ends_with_the_access_exit_code(build_probe):  # noqa: F811 - pytest fixture shared from the sibling module
    refusal = (
        "Live unavailable — OpenF1 refused access (HTTP 401). Live data needs an OpenF1 subscription: "
        "set OPENF1_USERNAME and OPENF1_PASSWORD."
    )
    probe = build_probe(lambda fake: lambda request: httpx.Response(401, json={}), IN_SESSION)

    reason = await run_app(probe, 1, IN_SESSION + timedelta(seconds=600), "deadline")

    assert reason == "stopped"
    statuses = [s["status"] for s in of_kind(probe, "sample")]
    assert refusal in statuses
    assert analyze(probe.ledger.records, SPONSOR_LIMITS, None, None).exit_code == 4


@pytest.mark.parametrize(("seconds", "reason"), [(299.0, None), (300.0, "access_denied")])
def test_five_minutes_of_refused_requests_stop_a_run_that_shows_no_refusal_text(build_probe, seconds, reason):  # noqa: F811 - pytest fixture shared from the sibling module
    probe = build_probe(lambda fake: lambda request: httpx.Response(200, json=[]), IN_SESSION)
    probe.transport.denied_since = IN_SESSION - timedelta(seconds=seconds)
    app: Any = SimpleNamespace(return_code=None)

    assert _stop_reason(probe, app, "Live: Race — waiting for data… · retrying (3)", IN_SESSION) == reason
