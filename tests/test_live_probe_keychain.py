"""Behavior tests for the Keychain reader of a scheduled probe run.

Each test replaces the `security` program with a fake. No test reads the real Keychain.
"""

import subprocess
import traceback
from collections.abc import Callable, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Any

import live_probe_keychain as kc
import pytest

from pitwall.openf1.auth import PASSWORD_ENV, USERNAME_ENV

USER = "user@example.test"
STORED = "pw-SECRET-1"
EMPTY = ""
CANARY = "CANARY-9f3"
ATTRIBUTES = b'keychain: "/Users/someone/Library/Keychains/login.keychain-db"\nclass: "genp"\n'


def security_form(value: str) -> bytes:
    """What `security find-generic-password -g` writes to stderr for one stored value.

    A model of print_buffer in Apple's SecurityTool (keychain_utilities.c). A
    plain byte is 0x20 to 0x7E without the backslash. One other byte puts the
    hexadecimal digits of each byte first.

    The model comes from the source code. No output of the real program backs
    it, because a test must not read a real Keychain item.
    check_openf1_login.py proves the reader on a real item.
    """
    data = value.encode()
    plain = [0x20 <= byte <= 0x7E and byte != 0x5C for byte in data]
    text = "password: "
    if not all(plain):
        text += "0x" + data.hex().upper() + (" " if any(plain) else "") + " "
    if any(plain):
        quoted = "".join(chr(byte) if ok else f"\\{byte:03o}" for byte, ok in zip(data, plain, strict=True))
        text += f'"{quoted}"'
    return f"{text}\n".encode("ascii")


def answer(code: int = 0, stderr: bytes = b"", stdout: bytes = b"") -> subprocess.CompletedProcess[bytes]:
    return subprocess.CompletedProcess(args=[], returncode=code, stdout=stdout, stderr=stderr)


NOT_FOUND = answer(
    44, stderr=b"security: SecKeychainSearchCopyNext: The specified item could not be found in the keychain.\n"
)


class FakeSecurity:
    """Stands in for /usr/bin/security: answers each account from a table and records each call."""

    def __init__(self, **accounts: subprocess.CompletedProcess[bytes] | Exception | str) -> None:
        self.accounts = accounts
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str]) -> subprocess.CompletedProcess[bytes]:
        self.calls.append(list(args))
        outcome = self.accounts.get(args[args.index("-a") + 1], NOT_FOUND)
        if isinstance(outcome, Exception):
            raise outcome
        if isinstance(outcome, str):
            return answer(stderr=security_form(outcome), stdout=ATTRIBUTES)
        return outcome


# --- the forms that `security -g` writes ----------------------------------------------------


FORMS = [
    ("pw-SECRET-1", b'password: "pw-SECRET-1"\n'),
    ("pé", b'password: 0x70C3A9  "p\\303\\251"\n'),
    ("é", b"password: 0xC3A9 \n"),
    ("a\\b", b'password: 0x615C62  "a\\134b"\n'),
    ("tab\there", b'password: 0x7461620968657265  "tab\\011here"\n'),
    ("", b"password: \n"),
]
FORM_IDS = ["plain", "mixed", "no-plain-byte", "backslash", "control-byte", "empty"]


@pytest.mark.parametrize(("value", "line"), FORMS, ids=FORM_IDS)
def test_parse_secret_reads_each_literal_form_of_the_security_program(value: str, line: bytes) -> None:
    assert kc.parse_secret(line) == value


@pytest.mark.parametrize(("value", "line"), FORMS, ids=FORM_IDS)
def test_the_model_writes_the_forms_of_the_security_program(value: str, line: bytes) -> None:
    assert security_form(value) == line


VALUES = [
    STORED,
    USER,
    'quo"te',
    '"',
    "0x41",
    "pé",
    "é",
    "a\\b",
    " space at each end ",
    "tab\there",
    "\U0001f3ce car",
    EMPTY,
]
VALUE_IDS = [
    "password",
    "address",
    "quote",
    "lone-quote",
    "hex-look",
    "accent",
    "accent-only",
    "backslash",
    "edge-spaces",
    "tab",
    "emoji",
    "empty",
]


@pytest.mark.parametrize("value", VALUES, ids=VALUE_IDS)
def test_parse_secret_reads_each_form_back_to_the_stored_value(value: str) -> None:
    assert kc.parse_secret(security_form(value)) == value


def test_parse_secret_finds_the_value_line_after_other_lines() -> None:
    stderr = b"security: a note\n" + security_form(STORED)

    assert kc.parse_secret(stderr) == STORED


@pytest.mark.parametrize(
    ("line", "value"),
    [
        (b"password: 0xc3a9 \n", "é"),
        (b"password: 0xC3A9\n", "é"),
        (b'password: 0x70C3A9 "p\\303\\251"\n', "pé"),
    ],
    ids=["small-letter-digits", "no-space-after-the-digits", "one-space-after-the-digits"],
)
def test_parse_secret_takes_the_value_from_the_digits_alone(line: bytes, value: str) -> None:
    # The digits give each byte of the value. The case of a digit and the text after the digits cannot change it.
    assert kc.parse_secret(line) == value


# The digits of the canary, in two parts: no part can be in an error text by chance.
DIGITS = CANARY.encode().hex().upper()
HEAD, TAIL = DIGITS[:10], DIGITS[10:]


@pytest.mark.parametrize(
    ("stderr", "leaks", "problem"),
    [
        (f"{CANARY}\n".encode(), [CANARY], kc.UNKNOWN_FORM),
        # The value line starts with the prefix. A line that holds the prefix after other text is not the value line.
        (f'security: password: "{CANARY}"\n'.encode(), [CANARY], kc.UNKNOWN_FORM),
        (f"password: {CANARY}\n".encode(), [CANARY], kc.UNKNOWN_FORM),
        (f'password: "{CANARY}\n'.encode(), [CANARY], kc.UNKNOWN_FORM),
        (f"password: 0x{CANARY} \n".encode(), [CANARY], kc.UNKNOWN_FORM),
        # bytes.fromhex skips white space. The real program writes none between two digits.
        (f'password: 0x{HEAD}\t{TAIL}  "{CANARY}"\n'.encode(), [HEAD, TAIL, CANARY], kc.UNKNOWN_FORM),
        (f"password: 0x{DIGITS}\r\n".encode(), [DIGITS], kc.UNKNOWN_FORM),
        (f"password: 0x{DIGITS[:-1]} \n".encode(), [DIGITS[:-1]], kc.UNKNOWN_FORM),
        (b"password: 0x \n", [], kc.UNKNOWN_FORM),
        # The real program writes nothing for an empty value, and no pair of quotes.
        (b'password: ""\n', [], kc.UNKNOWN_FORM),
        # The real program writes one value line.
        (f'password: "{CANARY}"\npassword: "second-{CANARY}"\n'.encode(), [CANARY], kc.UNKNOWN_FORM),
        # A decode error names the byte as 0xff, and the answer holds the digits FFFE.
        (b"password: 0xFFFE \n", ["0xff", "FFFE"], kc.NOT_TEXT),
        (b'password: 0x610062  "a\\000b"\n', ["610062", "a\\000b"], kc.NOT_TEXT),
        # The real program puts the digits first for each of the next four values.
        (f'password: "p\xe9-{CANARY}"\n'.encode("latin-1"), [CANARY], kc.UNKNOWN_FORM),
        (f'password: "a\\134b-{CANARY}"\n'.encode(), [CANARY], kc.UNKNOWN_FORM),
        (f'password: "{CANARY}\x7f"\n'.encode(), [CANARY], kc.UNKNOWN_FORM),
        (f'password: "tab\t{CANARY}"\n'.encode(), [CANARY], kc.UNKNOWN_FORM),
    ],
    ids=[
        "no-value-line",
        "prefix-inside-a-line",
        "bare-text",
        "open-quote",
        "bad-digits",
        "tab-between-digits",
        "carriage-return-after-digits",
        "odd-count-of-digits",
        "no-digits",
        "empty-pair-of-quotes",
        "two-value-lines",
        "not-utf8",
        "nul-character",
        "high-byte-in-quotes",
        "backslash-in-quotes",
        "delete-in-quotes",
        "tab-in-quotes",
    ],
)
def test_parse_secret_refuses_a_form_it_does_not_know_and_shows_none_of_it(
    stderr: bytes, leaks: list[str], problem: str
) -> None:
    with pytest.raises(kc.KeychainError) as caught:
        kc.parse_secret(stderr)

    assert str(caught.value) == problem
    shown = "".join(traceback.format_exception(caught.value))
    assert [leak for leak in leaks if leak in shown] == []
    # An error that is the cause or the context of this one can hold the bytes of the value.
    assert (caught.value.__cause__, caught.value.__context__) == (None, None)


# --- one item ---------------------------------------------------------------------------------


def test_read_item_gives_the_stored_value() -> None:
    assert kc.read_item("password", FakeSecurity(password=STORED)) == STORED


def test_read_item_asks_for_one_account_of_the_pitwall_service_and_puts_no_value_on_the_command_line() -> None:
    security = FakeSecurity(username=USER)

    kc.read_item("username", security)

    assert security.calls == [["find-generic-password", "-s", "dev.pitwall.openf1", "-a", "username", "-g"]]


def test_read_item_gives_none_when_the_keychain_has_no_such_item() -> None:
    assert kc.read_item("password", FakeSecurity()) is None


@pytest.mark.parametrize("code", [1, 36, 51, 128])
def test_read_item_reports_the_exit_code_of_a_failed_read_and_none_of_the_output(code: int) -> None:
    security = FakeSecurity(password=answer(code, stderr=f"{CANARY}\n".encode(), stdout=CANARY.encode()))

    with pytest.raises(kc.KeychainError) as caught:
        kc.read_item("password", security)

    assert str(caught.value) == f"security exited with code {code} for the account password"


def test_read_item_names_the_account_of_a_value_it_cannot_read() -> None:
    security = FakeSecurity(username=answer(stderr=f"password: {CANARY}\n".encode()))

    with pytest.raises(kc.KeychainError) as caught:
        kc.read_item("username", security)

    assert str(caught.value) == "security wrote the value in a form that this reader does not know (account username)"
    assert (caught.value.__cause__, caught.value.__context__) == (None, None)


# --- the real `security` call -----------------------------------------------------------------


def test_run_security_runs_the_system_program_with_a_time_limit_and_no_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_run(command: Sequence[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
        seen["command"] = list(command)
        seen["options"] = options
        return answer()

    monkeypatch.setattr(kc.subprocess, "run", fake_run)

    kc.run_security(["find-generic-password", "-g"])

    assert seen["command"] == ["/usr/bin/security", "find-generic-password", "-g"]
    assert seen["options"] == {"capture_output": True, "stdin": subprocess.DEVNULL, "timeout": 10.0, "check": False}


def test_run_security_reports_a_keychain_that_does_not_answer_and_none_of_the_partial_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def hang(command: Sequence[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
        raise subprocess.TimeoutExpired(command, options["timeout"], output=CANARY.encode(), stderr=CANARY.encode())

    monkeypatch.setattr(kc.subprocess, "run", hang)

    with pytest.raises(kc.KeychainError) as caught:
        kc.run_security(["find-generic-password"])

    assert str(caught.value) == "security gave no answer in 10 seconds (a locked Keychain asks on the screen)"
    assert CANARY not in "".join(traceback.format_exception(caught.value))
    # The timeout error holds the partial output, so it is not the cause and not the context.
    assert (caught.value.__cause__, caught.value.__context__) == (None, None)


def test_run_security_reports_a_program_that_cannot_start(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(command: Sequence[str], **options: Any) -> subprocess.CompletedProcess[bytes]:
        raise FileNotFoundError(2, "No such file or directory", "/usr/bin/security")

    monkeypatch.setattr(kc.subprocess, "run", missing)

    with pytest.raises(kc.KeychainError) as caught:
        kc.run_security(["find-generic-password"])

    assert str(caught.value) == "cannot run security: [Errno 2] No such file or directory: '/usr/bin/security'"


# --- a real child process in the place of `security` -----------------------------------------


def stand_in(folder: Path, body: str) -> str:
    """The path of a shell script that runs in the place of the `security` program."""
    program = folder / "security"
    program.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    program.chmod(0o755)
    return str(program)


def test_run_security_gives_the_exit_code_and_each_output_of_a_real_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = "printf 'class: \"genp\"\\n'; printf 'password: \"pw-SECRET-1\"\\n' >&2; exit 3"
    monkeypatch.setattr(kc, "SECURITY", stand_in(tmp_path, body))

    done = kc.run_security(["find-generic-password", "-g"])

    assert (done.returncode, done.stdout, done.stderr) == (3, b'class: "genp"\n', b'password: "pw-SECRET-1"\n')


def test_read_item_reads_the_value_that_a_real_child_writes_to_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(kc, "SECURITY", stand_in(tmp_path, "printf 'password: \"pw-SECRET-1\"\\n' >&2"))

    assert kc.read_item("password") == STORED


def test_read_item_gives_none_when_a_real_child_exits_with_the_code_for_no_item(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(kc, "SECURITY", stand_in(tmp_path, "exit 44"))

    assert kc.read_item("password") is None


def test_run_security_stops_a_real_child_that_does_not_answer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The child runs much longer than the limit. Without the limit it ends with code 0 and this test gets no error.
    monkeypatch.setattr(kc, "SECURITY", stand_in(tmp_path, "exec sleep 30"))
    monkeypatch.setattr(kc, "SECURITY_TIMEOUT_S", 0.2)

    with pytest.raises(kc.KeychainError, match="security gave no answer"):
        kc.run_security(["find-generic-password"])


# --- the login --------------------------------------------------------------------------------


def test_stored_login_gives_both_values_under_the_names_the_probe_reads() -> None:
    security = FakeSecurity(username=USER, password=STORED)

    assert kc.stored_login(security) == {"OPENF1_USERNAME": USER, "OPENF1_PASSWORD": STORED}


def test_stored_login_reads_each_account_one_time() -> None:
    security = FakeSecurity(username=USER, password=STORED)

    kc.stored_login(security)

    assert [call[-2] for call in security.calls] == ["username", "password"]


def test_stored_login_is_empty_when_the_keychain_holds_no_login() -> None:
    assert kc.stored_login(FakeSecurity()) == {}


@pytest.mark.parametrize(("stored", "missing"), [("username", "password"), ("password", "username")])
def test_stored_login_reports_a_login_that_is_half_stored(stored: str, missing: str) -> None:
    security = FakeSecurity(**{stored: STORED})

    with pytest.raises(kc.KeychainError) as caught:
        kc.stored_login(security)

    assert str(caught.value) == (
        f"the Keychain holds no value for the account {missing} of the service dev.pitwall.openf1"
    )


def test_stored_login_reads_an_empty_value_as_a_missing_value() -> None:
    security = FakeSecurity(username=USER, password=EMPTY)

    with pytest.raises(kc.KeychainError, match="holds no value for the account password"):
        kc.stored_login(security)


def test_stored_login_passes_a_failed_read_to_the_caller() -> None:
    security = FakeSecurity(username=USER, password=answer(36))

    with pytest.raises(kc.KeychainError, match="code 36"):
        kc.stored_login(security)


# --- the variables for the probe ----------------------------------------------------------------

LOGIN = {"OPENF1_USERNAME": USER, "OPENF1_PASSWORD": STORED}
SHELL = {"HOME": "/Users/someone"}


def stored() -> dict[str, str]:
    return dict(LOGIN)


def never_read() -> dict[str, str]:
    pytest.fail("the Keychain was read")


def raising(error: Exception) -> Callable[[], dict[str, str]]:
    def read() -> dict[str, str]:
        raise error

    return read


def test_the_login_variables_are_the_two_names_that_the_app_reads() -> None:
    assert kc.LOGIN_VARIABLES == {"username": USERNAME_ENV, "password": PASSWORD_ENV}


def test_probe_environ_adds_the_stored_login_to_the_other_variables() -> None:
    assert kc.probe_environ(SHELL, stored) == {**SHELL, **LOGIN}


def test_probe_environ_gives_a_new_mapping_and_does_not_change_the_one_it_gets() -> None:
    environ = MappingProxyType(dict(SHELL))

    result = kc.probe_environ(environ, stored)

    assert result is not environ
    assert dict(environ) == SHELL


@pytest.mark.parametrize("name", sorted(LOGIN))
def test_probe_environ_does_not_read_the_keychain_when_a_login_variable_has_a_value(name: str) -> None:
    environ = {**SHELL, name: "from-the-shell"}

    assert kc.probe_environ(environ, never_read) == environ


def test_probe_environ_reads_the_keychain_when_a_login_variable_is_empty() -> None:
    assert kc.probe_environ({**SHELL, "OPENF1_USERNAME": ""}, stored) == {**SHELL, **LOGIN}


def test_probe_environ_without_a_stored_login_gives_the_same_variables() -> None:
    assert kc.probe_environ(SHELL, dict) == SHELL


def test_probe_environ_passes_a_keychain_failure_to_the_caller() -> None:
    read = raising(kc.KeychainError("security exited with code 36 for the account username"))

    with pytest.raises(kc.KeychainError, match="code 36"):
        kc.probe_environ(SHELL, read)


def test_probe_environ_reads_the_login_with_the_security_program_when_no_reader_is_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    security = FakeSecurity(username=USER, password=STORED)
    monkeypatch.setattr(kc.subprocess, "run", lambda command, **options: security(command[1:]))

    assert kc.probe_environ(SHELL) == {**SHELL, **LOGIN}


@pytest.mark.parametrize(
    ("environ", "holds"),
    [
        ({}, False),
        (SHELL, False),
        ({"OPENF1_USERNAME": ""}, False),
        ({"OPENF1_USERNAME": "user"}, True),
        ({"OPENF1_PASSWORD": "word"}, True),
    ],
    ids=["empty", "other-variables", "empty-value", "username", "password"],
)
def test_holds_login_value_is_true_when_a_login_variable_has_a_value(environ: dict[str, str], holds: bool) -> None:
    assert kc.holds_login_value(environ) is holds
