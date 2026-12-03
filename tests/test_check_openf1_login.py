"""Behavior tests for the check of the OpenF1 login that a scheduled probe run uses.

Each test replaces OpenF1 with a fake transport and the Keychain with a function
or a fake `security` program. No test reads the real Keychain, and no test sends
a request.
"""

import functools
import inspect
from collections.abc import Callable, Mapping
from urllib.parse import parse_qsl

import check_openf1_login as col
import httpx
import live_probe_keychain as kc
import pytest
from test_live_probe_keychain import FakeSecurity

USER = "user@example.test"
PASSWORD = "pw-SECRET-1"  # noqa: S105 - a made-up value
TOKEN = "tok-SECRET-2"  # noqa: S105 - a made-up value
LOGIN = {"OPENF1_USERNAME": USER, "OPENF1_PASSWORD": PASSWORD}
SECRETS = [USER, PASSWORD, TOKEN]


class FakeOpenF1:
    """Stands in for api.openf1.org: answers the token request and the data request, and records each request."""

    def __init__(
        self, token_status: int = 200, data_status: int = 200, error: Exception | None = None, token: str = TOKEN
    ) -> None:
        self.token_status = token_status
        self.data_status = data_status
        self.error = error
        self.token = token
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        if request.url.path == "/token":
            return httpx.Response(self.token_status, json={"access_token": self.token, "expires_in": "3600"})
        return httpx.Response(self.data_status, json=[])


async def no_wait(seconds: float) -> None:
    """The client never waits in a test."""


def stored() -> dict[str, str]:
    return dict(LOGIN)


def never_read() -> dict[str, str]:
    pytest.fail("the Keychain was read")


def raising(error: Exception) -> Callable[[], dict[str, str]]:
    def read() -> dict[str, str]:
        raise error

    return read


def asker(openf1: FakeOpenF1) -> col.Ask:
    """The real request code of the check, on a fake transport and with no wait."""
    return functools.partial(col.ask_openf1, transport=httpx.MockTransport(openf1), sleep=no_wait)


def run_check(
    openf1: FakeOpenF1, environ: Mapping[str, str] | None = None, read: Callable[[], dict[str, str]] = stored
) -> int:
    return col.main([], environ=environ or {}, read=read, ask=asker(openf1))


# --- a login that OpenF1 accepts ------------------------------------------------------------------


def test_a_login_from_the_keychain_that_openf1_accepts(capsys: pytest.CaptureFixture[str]) -> None:
    code = run_check(FakeOpenF1())

    shown = capsys.readouterr()
    assert code == 0
    assert shown.out == "check_openf1_login: accepted: OpenF1 accepted the login from the Keychain\n"
    assert shown.err == ""


def test_the_check_logs_in_and_then_asks_for_the_latest_session_with_the_token() -> None:
    openf1 = FakeOpenF1()

    run_check(openf1)

    token_request, data_request = openf1.requests
    assert (token_request.method, str(token_request.url)) == ("POST", "https://api.openf1.org/token")
    assert dict(parse_qsl(token_request.content.decode())) == {"username": USER, "password": PASSWORD}
    assert (data_request.method, str(data_request.url)) == (
        "GET",
        "https://api.openf1.org/v1/sessions?session_key=latest",
    )
    assert data_request.headers["Authorization"] == f"Bearer {TOKEN}"


def test_a_login_from_the_environment_is_checked_without_the_keychain(capsys: pytest.CaptureFixture[str]) -> None:
    code = run_check(FakeOpenF1(), environ=LOGIN, read=never_read)

    assert code == 0
    assert capsys.readouterr().out == "check_openf1_login: accepted: OpenF1 accepted the login from the environment\n"


# --- a login that OpenF1 does not accept ----------------------------------------------------------


@pytest.mark.parametrize("status", [400, 401, 403, 422])
def test_a_login_that_openf1_refuses(status: int, capsys: pytest.CaptureFixture[str]) -> None:
    openf1 = FakeOpenF1(token_status=status)

    code = run_check(openf1)

    shown = capsys.readouterr()
    assert code == 6
    assert shown.err == (
        f"check_openf1_login: refused: OpenF1 did not accept the login from the Keychain (HTTP {status})\n"
    )
    assert shown.out == ""
    assert len(openf1.requests) == 1


@pytest.mark.parametrize("status", [401, 403])
def test_a_request_that_openf1_refuses_after_the_login(status: int, capsys: pytest.CaptureFixture[str]) -> None:
    code = run_check(FakeOpenF1(data_status=status))

    shown = capsys.readouterr()
    assert code == 7
    assert shown.err == (
        "check_openf1_login: refused: OpenF1 accepted the login from the Keychain, "
        f"then refused the request (HTTP {status})\n"
    )
    assert shown.out == ""


# --- no answer, no login, no Keychain -------------------------------------------------------------


@pytest.mark.parametrize("status", [404, 405, 408, 429, 500, 503])
def test_a_token_request_that_fails_for_a_cause_other_than_the_login_is_not_a_refusal(
    status: int, capsys: pytest.CaptureFixture[str]
) -> None:
    code = run_check(FakeOpenF1(token_status=status))

    assert code == 4
    assert capsys.readouterr().err == (
        f"check_openf1_login: not checked: OpenF1 gave no usable token (HTTP {status})\n"
    )


def test_a_token_answer_without_a_token_is_not_a_refusal(capsys: pytest.CaptureFixture[str]) -> None:
    code = run_check(FakeOpenF1(token=""))

    assert code == 4
    assert capsys.readouterr().err == "check_openf1_login: not checked: OpenF1 gave no usable token (HTTP 200)\n"


def test_openf1_that_cannot_be_reached(capsys: pytest.CaptureFixture[str]) -> None:
    code = run_check(FakeOpenF1(error=httpx.ConnectError("no route to the host")))

    assert code == 4
    assert capsys.readouterr().err == (
        "check_openf1_login: not checked: OpenF1 gave no usable answer (OpenF1NetworkError)\n"
    )


def test_a_data_request_that_fails_after_the_login(capsys: pytest.CaptureFixture[str]) -> None:
    code = run_check(FakeOpenF1(data_status=500))

    assert code == 4
    assert capsys.readouterr().err == (
        "check_openf1_login: not checked: OpenF1 gave no usable answer (OpenF1HttpError)\n"
    )


def test_no_login_in_the_environment_and_none_in_the_keychain(capsys: pytest.CaptureFixture[str]) -> None:
    openf1 = FakeOpenF1()

    code = run_check(openf1, read=dict)

    assert code == 3
    assert capsys.readouterr().err == (
        "check_openf1_login: no login: the environment has none, "
        "and the Keychain has none for the service dev.pitwall.openf1\n"
    )
    assert openf1.requests == []


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("OPENF1_USERNAME", "OPENF1_PASSWORD is not set, but OPENF1_USERNAME is set. Set both or neither."),
        ("OPENF1_PASSWORD", "OPENF1_USERNAME is not set, but OPENF1_PASSWORD is set. Set both or neither."),
    ],
)
def test_half_a_login_in_the_environment_is_a_usage_error(
    name: str, message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    openf1 = FakeOpenF1()

    code = run_check(openf1, environ={name: "from-the-shell"}, read=never_read)

    assert code == 2
    assert capsys.readouterr().err == f"check_openf1_login: {message}\n"
    assert openf1.requests == []


def test_a_keychain_that_cannot_be_read(capsys: pytest.CaptureFixture[str]) -> None:
    openf1 = FakeOpenF1()
    read = raising(kc.KeychainError("security exited with code 36 for the account username"))

    code = run_check(openf1, read=read)

    assert code == 5
    assert capsys.readouterr().err == (
        "check_openf1_login: cannot read the login from the Keychain: "
        "security exited with code 36 for the account username\n"
    )
    assert openf1.requests == []


# --- what the check shows, and how it starts --------------------------------------------------------


@pytest.mark.parametrize(
    "openf1",
    [
        FakeOpenF1(),
        FakeOpenF1(token_status=401),
        FakeOpenF1(token_status=500),
        FakeOpenF1(data_status=403),
        FakeOpenF1(data_status=500),
        FakeOpenF1(error=httpx.ConnectError("no route to the host")),
    ],
    ids=["accepted", "login-refused", "no-token", "request-refused", "request-failed", "not-reached"],
)
def test_no_output_holds_a_stored_value_or_the_token(openf1: FakeOpenF1, capsys: pytest.CaptureFixture[str]) -> None:
    run_check(openf1)

    shown = "".join(capsys.readouterr())
    assert [secret for secret in SECRETS if secret in shown] == []


def test_the_entry_reads_the_environment_of_the_process_when_none_is_given(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OPENF1_USERNAME", USER)
    monkeypatch.setenv("OPENF1_PASSWORD", PASSWORD)

    code = col.main([], read=never_read, ask=asker(FakeOpenF1()))

    assert code == 0
    assert capsys.readouterr().out == "check_openf1_login: accepted: OpenF1 accepted the login from the environment\n"


def test_the_entry_reads_the_login_with_the_security_program_when_no_reader_is_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    security = FakeSecurity(username=USER, password=PASSWORD)
    monkeypatch.setattr(kc.subprocess, "run", lambda command, **options: security(command[1:]))
    openf1 = FakeOpenF1()

    code = col.main([], environ={}, ask=asker(openf1))

    assert code == 0
    assert dict(parse_qsl(openf1.requests[0].content.decode())) == {"username": USER, "password": PASSWORD}


def test_the_entry_asks_the_real_openf1_when_no_asker_is_given() -> None:
    assert inspect.signature(col.main).parameters["ask"].default is col.ask_openf1


def test_an_argument_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        col.main(["extra"])

    assert caught.value.code == 2
    assert "unrecognized arguments: extra" in capsys.readouterr().err
