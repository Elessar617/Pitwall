from collections.abc import Mapping
from dataclasses import dataclass, field

USERNAME_ENV = "OPENF1_USERNAME"
PASSWORD_ENV = "OPENF1_PASSWORD"  # noqa: S105 - the name of an environment variable, not a secret


class CredentialsError(ValueError):
    """Only one of the two login variables is set."""

    def __init__(self, set_name: str, missing_name: str) -> None:
        super().__init__(f"{missing_name} is not set, but {set_name} is set. Set both or neither.")


@dataclass(frozen=True)
class OpenF1Credentials:
    """Login for the OpenF1 token endpoint. The username and the password stay out of repr and str."""

    username: str = field(repr=False)
    password: str = field(repr=False)


def credentials_from_env(environ: Mapping[str, str]) -> OpenF1Credentials | None:
    """Read the login from the given mapping. An empty value counts as not set.

    Returns None when both variables are unset. Raises CredentialsError when
    exactly one is set. The caller passes the mapping: this module never reads
    the process environment.
    """
    username = environ.get(USERNAME_ENV, "")
    password = environ.get(PASSWORD_ENV, "")
    if username and password:
        return OpenF1Credentials(username=username, password=password)
    if username:
        raise CredentialsError(USERNAME_ENV, PASSWORD_ENV)
    if password:
        raise CredentialsError(PASSWORD_ENV, USERNAME_ENV)
    return None
