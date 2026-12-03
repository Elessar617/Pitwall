"""Check the OpenF1 login that a scheduled probe run uses.

    uv run python scripts/check_openf1_login.py

The check gets the login as `run-job` of schedule_live_probe.py gets it: from
the two login variables of the environment, or from the macOS Keychain when
the environment holds no login value (see live_probe_keychain.py). It logs in
to OpenF1 and asks for the latest session, which is two requests. It prints
one line and no stored value. Exit codes:

    0  OpenF1 accepted the login
    1  internal error: a crash, with its traceback on stderr
    2  usage: an argument, or only one of the two login values
    3  no login: the environment has none, and the Keychain has none
    4  not checked: OpenF1 gave no usable answer
    5  the Keychain could not be read
    6  OpenF1 refused the login
    7  OpenF1 accepted the login, then refused the request
"""

import argparse
import asyncio
import os
import sys
from collections.abc import Awaitable, Callable, Mapping, Sequence

import httpx
import live_probe_keychain

from pitwall.openf1 import (
    CredentialsError,
    OpenF1AccessDeniedError,
    OpenF1Client,
    OpenF1Credentials,
    OpenF1Error,
    OpenF1LoginError,
    credentials_from_env,
)

EXIT_ACCEPTED = 0
EXIT_USAGE = 2
EXIT_NO_LOGIN = 3
EXIT_OPENF1 = 4
EXIT_KEYCHAIN = 5
EXIT_LOGIN_REFUSED = 6
EXIT_REQUEST_REFUSED = 7

# The answers to the token request that say the login is wrong. Each other failure of that
# request has a different cause: the address, the request rate, or the server.
LOGIN_REFUSED_STATUSES = (400, 401, 403, 422)

Ask = Callable[[OpenF1Credentials], None]


def ask_openf1(
    credentials: OpenF1Credentials,
    transport: httpx.AsyncBaseTransport | None = None,
    sleep: Callable[[float], Awaitable[None]] | None = None,
) -> None:
    """Log in to OpenF1, then ask for the latest session. The client raises when OpenF1 refuses a step."""

    async def ask() -> None:
        async with OpenF1Client(transport=transport, sleep=sleep, credentials=credentials) as client:
            await client.get_sessions("latest")

    asyncio.run(ask())


def _verdict(credentials: OpenF1Credentials, source: str, ask: Ask) -> tuple[int, str]:
    """Ask OpenF1, and give the exit code and the line for its answer."""
    try:
        ask(credentials)
    except OpenF1LoginError as exc:
        if exc.status in LOGIN_REFUSED_STATUSES:
            return EXIT_LOGIN_REFUSED, f"refused: OpenF1 did not accept the login from {source} (HTTP {exc.status})"
        return EXIT_OPENF1, f"not checked: OpenF1 gave no usable token (HTTP {exc.status})"
    except OpenF1AccessDeniedError as exc:
        return EXIT_REQUEST_REFUSED, (
            f"refused: OpenF1 accepted the login from {source}, then refused the request (HTTP {exc.status})"
        )
    except OpenF1Error as exc:
        # Only the class name: the text of an error can hold a part of a request.
        return EXIT_OPENF1, f"not checked: OpenF1 gave no usable answer ({type(exc).__name__})"
    return EXIT_ACCEPTED, f"accepted: OpenF1 accepted the login from {source}"


def check(environ: Mapping[str, str], read: live_probe_keychain.ReadLogin, ask: Ask) -> tuple[int, str]:
    """The exit code and the one line to print. No line holds a stored value."""
    source = "the environment" if live_probe_keychain.holds_login_value(environ) else "the Keychain"
    try:
        credentials = credentials_from_env(live_probe_keychain.probe_environ(environ, read))
    except live_probe_keychain.KeychainError as exc:
        return EXIT_KEYCHAIN, f"cannot read the login from the Keychain: {exc}"
    except CredentialsError as exc:
        return EXIT_USAGE, str(exc)
    if credentials is None:
        service = live_probe_keychain.SERVICE
        return EXIT_NO_LOGIN, f"no login: the environment has none, and the Keychain has none for the service {service}"
    return _verdict(credentials, source, ask)


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    read: live_probe_keychain.ReadLogin = live_probe_keychain.stored_login,
    ask: Ask = ask_openf1,
) -> int:
    """Run the check. The line goes to stdout when OpenF1 accepted the login, and to stderr in each other case."""
    parser = argparse.ArgumentParser(
        prog="check_openf1_login.py",
        description="Check the OpenF1 login that a scheduled probe run uses. The check prints no stored value.",
        epilog=(
            "exit codes: 0 accepted, 1 internal error, 2 usage or half a login, 3 no login, "
            "4 no usable answer from OpenF1, 5 the Keychain could not be read, 6 login refused, "
            "7 request refused after the login"
        ),
    )
    parser.parse_args(argv)
    code, line = check(os.environ if environ is None else environ, read, ask)
    print(f"check_openf1_login: {line}", file=sys.stdout if code == EXIT_ACCEPTED else sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
