"""Read the OpenF1 login for a scheduled probe run from the macOS Keychain.

A launchd job has no terminal and does not get the variables of a shell. The
owner of the Mac stores the login one time. `security` asks for each value, so
no value goes into the shell history:

    security add-generic-password -U -s dev.pitwall.openf1 -a username -w
    security add-generic-password -U -s dev.pitwall.openf1 -a password -w

`run-job` of schedule_live_probe.py gives the two values to the probe as its
two login variables, in a mapping. check_openf1_login.py checks the stored
login.

No stored value goes into a command line, a log, an error message, or the
environment of a process.
"""

import subprocess
from collections.abc import Callable, Mapping, Sequence

from pitwall.openf1.auth import PASSWORD_ENV, USERNAME_ENV

SECURITY = "/usr/bin/security"
SERVICE = "dev.pitwall.openf1"
# The Keychain account of each value, and the variable the probe reads the value from.
LOGIN_VARIABLES = {"username": USERNAME_ENV, "password": PASSWORD_ENV}
# A locked Keychain asks on the screen. A scheduled job has no person to answer, so the read has a time limit.
SECURITY_TIMEOUT_S = 10.0
# `security` exits with 44 when the Keychain has no such item (measured on macOS 27.0). The code is
# the low byte of the status -25300. A different status with the same low byte also reads as no item.
# That is accepted: the job then runs the probe without a login and says so.
ITEM_NOT_FOUND = 44
VALUE_PREFIX = b"password: "
BACKSLASH = 0x5C
HEX_DIGITS = frozenset(b"0123456789ABCDEFabcdef")
UNKNOWN_FORM = "security wrote the value in a form that this reader does not know"
NOT_TEXT = "the stored value is not plain UTF-8 text"

Run = Callable[[Sequence[str]], subprocess.CompletedProcess[bytes]]
ReadLogin = Callable[[], dict[str, str]]


class KeychainError(Exception):
    """The Keychain could not be read. The text never holds a stored value.

    No error that holds the output of `security` is the cause or the context
    of this one, because a crash report can show the full chain of an error.

    One class is sufficient. A caller prints the text and does not tell one
    failure from another, so each raise site holds its own message.
    """


def run_security(args: Sequence[str]) -> subprocess.CompletedProcess[bytes]:
    """Run one `security` command and give back its exit code and its output as bytes."""
    command = [SECURITY, *args]
    try:
        done = subprocess.run(  # noqa: S603 - fixed program and no shell. The arguments are fixed words, never a stored value
            command, capture_output=True, stdin=subprocess.DEVNULL, timeout=SECURITY_TIMEOUT_S, check=False
        )
    except subprocess.TimeoutExpired:
        # The timeout error holds the partial output. The raise is after this block,
        # so that error is not the context of the new error.
        done = None
    except OSError as exc:
        raise KeychainError(f"cannot run security: {exc}") from exc  # noqa: TRY003 - one-use message, see KeychainError
    if done is None:
        raise KeychainError(  # noqa: TRY003 - one-use message, see KeychainError
            f"security gave no answer in {SECURITY_TIMEOUT_S:.0f} seconds (a locked Keychain asks on the screen)"
        )
    return done


def parse_secret(stderr: bytes) -> str:
    """The value from the `password: ` line that `security -g` writes to stderr.

    The form is print_buffer of Apple's SecurityTool (keychain_utilities.c). A
    value of plain bytes only is in double quotes, with nothing escaped. One
    other byte puts 0x and the hexadecimal digits of each byte first. An empty
    value gives nothing after the prefix.

    The value comes from the digits, or from the plain bytes in the quotes. A
    different form there is an error, because a guess can give a wrong value.
    The digits end at the first space or at the end of the line. The text
    after that space is not read: it cannot change the value.
    """
    lines = [line for line in stderr.split(b"\n") if line.startswith(VALUE_PREFIX)]
    if len(lines) != 1:
        raise KeychainError(UNKNOWN_FORM)
    return _decode(lines[0].removeprefix(VALUE_PREFIX))


def _is_plain(byte: int) -> bool:
    """True for a byte that `security` writes as it is: 0x20 to 0x7E, but not the backslash."""
    return 0x20 <= byte <= 0x7E and byte != BACKSLASH


def _decode(written: bytes) -> str:
    if written.startswith(b"0x"):
        return _from_hexadecimal(written[2:].split(b" ", 1)[0])
    if written == b"":
        return ""
    in_quotes = len(written) >= 3 and written[:1] == b'"' and written[-1:] == b'"'
    if in_quotes and all(_is_plain(byte) for byte in written[1:-1]):
        return written[1:-1].decode("ascii")
    raise KeychainError(UNKNOWN_FORM)


def _from_hexadecimal(digits: bytes) -> str:
    # bytes.fromhex skips white space, so each character gets a check first. The digits are in pairs.
    if len(digits) < 2 or len(digits) % 2 != 0 or not all(digit in HEX_DIGITS for digit in digits):
        raise KeychainError(UNKNOWN_FORM)
    try:
        value = bytes.fromhex(digits.decode("ascii")).decode("utf-8")
    except ValueError:
        # A decode error holds the bytes of the value. The raise is after this block,
        # so that error is not the context of the new error.
        value = None
    # A variable of the environment cannot hold a NUL character.
    if value is None or "\x00" in value:
        raise KeychainError(NOT_TEXT)
    return value


def read_item(account: str, run: Run = run_security) -> str | None:
    """One stored value, or None when the Keychain has no such item."""
    done = run(["find-generic-password", "-s", SERVICE, "-a", account, "-g"])
    if done.returncode == ITEM_NOT_FOUND:
        return None
    if done.returncode != 0:
        raise KeychainError(  # noqa: TRY003 - one-use message, see KeychainError
            f"security exited with code {done.returncode} for the account {account}"
        )
    try:
        return parse_secret(done.stderr)
    except KeychainError as exc:
        # The raise is after this block, so the new error has no context.
        problem = str(exc)
    raise KeychainError(f"{problem} (account {account})")  # noqa: TRY003 - one-use message, see KeychainError


def stored_login(run: Run = run_security) -> dict[str, str]:
    """The login as the two variables of the probe, or nothing when the Keychain holds no login."""
    values = {account: read_item(account, run) or "" for account in LOGIN_VARIABLES}
    missing = [account for account, value in values.items() if not value]
    if len(missing) == 1:
        raise KeychainError(  # noqa: TRY003 - one-use message, see KeychainError
            f"the Keychain holds no value for the account {missing[0]} of the service {SERVICE}"
        )
    if missing:
        return {}
    return {LOGIN_VARIABLES[account]: value for account, value in values.items()}


def holds_login_value(environ: Mapping[str, str]) -> bool:
    """True when one of the two login variables has a value. An empty value counts as not set."""
    return any(environ.get(name) for name in LOGIN_VARIABLES.values())


def probe_environ(environ: Mapping[str, str], read: ReadLogin = stored_login) -> Mapping[str, str]:
    """The variables for the probe: `environ`, plus the stored login when `environ` holds no login value.

    The stored login goes into a new mapping. `environ` does not change, so a
    child process of the caller does not get the login.
    """
    if holds_login_value(environ):
        return environ
    return {**environ, **read()}
