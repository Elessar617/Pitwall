from collections.abc import Mapping
from dataclasses import dataclass, field

USERNAME_ENV = "OPENF1_USERNAME"
PASSWORD_ENV = "OPENF1_PASSWORD"  # noqa: S105 - the name of an environment variable, not a secret


class CredentialsError(ValueError):
    """The login variables are unusable. The text names a variable, never a value."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class CredentialsEncodingError(CredentialsError):
    """A login value cannot be encoded as UTF-8. The text names the variable, never the value."""

    def __init__(self, name: str) -> None:
        super().__init__(f"{name} is not valid UTF-8 text. Set it to plain text and start again.")


def _half_set(set_name: str, missing_name: str) -> CredentialsError:
    """Build the error for a login with only one of the two variables set."""
    return CredentialsError(f"{missing_name} is not set, but {set_name} is set. Set both or neither.")


@dataclass(frozen=True)
class OpenF1Credentials:
    """Login for the OpenF1 token endpoint. The username and the password stay out of repr and str."""

    username: str = field(repr=False)
    password: str = field(repr=False)


def _is_utf8(value: str) -> bool:
    """False for a str that cannot be encoded, for example a lone surrogate from a non-UTF-8 environment."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def credentials_from_env(environ: Mapping[str, str]) -> OpenF1Credentials | None:
    """Read the login from the given mapping. An empty value counts as not set.

    Returns None when both variables are unset. Raises CredentialsError when
    exactly one is set, and CredentialsEncodingError when a value is not UTF-8 text.
    The caller passes the mapping. This module never reads the process environment.
    """
    username = environ.get(USERNAME_ENV, "")
    password = environ.get(PASSWORD_ENV, "")
    if username and password:
        # The checks run outside any except block, so the error has no cause and no context.
        if not _is_utf8(username):
            raise CredentialsEncodingError(USERNAME_ENV)
        if not _is_utf8(password):
            raise CredentialsEncodingError(PASSWORD_ENV)
        return OpenF1Credentials(username=username, password=password)
    if username:
        raise _half_set(USERNAME_ENV, PASSWORD_ENV)
    if password:
        raise _half_set(PASSWORD_ENV, USERNAME_ENV)
    return None
