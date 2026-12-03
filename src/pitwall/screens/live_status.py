"""Status texts of the Live screen for a refused or failed login. Pure: no Textual import."""

import re

from pitwall.openf1.auth import PASSWORD_ENV, USERNAME_ENV
from pitwall.openf1.errors import OpenF1HttpError, OpenF1LoginError


def refused_status(status: int, *, has_credentials: bool) -> str:
    base = f"Live unavailable — OpenF1 refused access (HTTP {status})."
    if has_credentials:
        return f"{base} Check that the account has an OpenF1 subscription."
    return f"{base} Live data needs an OpenF1 subscription: set {USERNAME_ENV} and {PASSWORD_ENV}."


def login_failed_status(exc: OpenF1LoginError) -> str:
    base = f"Live unavailable — OpenF1 login failed (HTTP {exc.status})."
    if exc.rejected:
        return f"{base} Check {USERNAME_ENV} and {PASSWORD_ENV}."
    return base


def discovery_status(exc: OpenF1HttpError, *, has_credentials: bool) -> str:
    """Status for a refusal or a login failure at discovery."""
    if isinstance(exc, OpenF1LoginError):
        return login_failed_status(exc)
    return refused_status(exc.status, has_credentials=has_credentials)


def stopped_status(exc: OpenF1HttpError) -> str:
    """Status for a loop that stopped because every request of a tick was refused."""
    if isinstance(exc, OpenF1LoginError):
        return f"Live stopped — OpenF1 login failed (HTTP {exc.status})."
    return f"Live stopped — OpenF1 refused access (HTTP {exc.status})."


_CLOCK = re.compile(r"\b\d{2}:\d{2}:\d{2}\b")


def map_caption(status_base: str, circuit_label: str | None) -> str:
    """Caption of the map: the circuit label and the data time of the status. Empty without a time."""
    match = _CLOCK.search(status_base)
    if match is None:
        return ""
    clock_text = f"{match.group(0)} UTC"
    return f"{circuit_label} · {clock_text}" if circuit_label else clock_text
