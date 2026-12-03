from pitwall.errors import DataParseError


class OpenF1Error(Exception):
    """Base exception for all OpenF1-related errors."""


class ReplayDataError(OpenF1Error):
    """Exception raised when loading or parsing replay data fails."""


class OpenF1HttpError(OpenF1Error):
    """Exception raised for non-200 HTTP responses from the OpenF1 API."""

    def __init__(self, status: int, message: str = "") -> None:
        super().__init__(message or f"HTTP request failed with status: {status}")
        self.status = status


class OpenF1RateLimitedError(OpenF1Error):
    """Exception raised when the client is rate-limited (HTTP 429) after retries are exhausted."""

    def __init__(self, message: str = "Rate limit exceeded after maximum retry attempts.") -> None:
        super().__init__(message)


class OpenF1NetworkError(OpenF1Error):
    """Exception raised for transport-level errors when communicating with the OpenF1 API."""

    def __init__(self, cause: Exception | str | None = None) -> None:
        suffix = f": {cause}" if cause else ""
        super().__init__(f"Transport error communicating with OpenF1 API{suffix}")


class OpenF1DataError(DataParseError, OpenF1Error):
    """Parse failure in an OpenF1 payload — a member of BOTH error taxonomies.

    Bridges the shared coercion boundary (which raises DataParseError, a
    JolpicaError) into the OpenF1 family so per-stream containment that
    catches OpenF1Error also contains malformed live data.
    """


class OpenF1AccessDeniedError(OpenF1HttpError):
    """OpenF1 answered a data request with HTTP 401 or 403.

    The text holds the status only: never a header, a body or a token.
    """

    def __init__(self, status: int) -> None:
        super().__init__(status, f"OpenF1 refused access (HTTP {status})")


class OpenF1LoginError(OpenF1HttpError):
    """The request for a bearer token failed.

    The text holds the status only: never a username, a password or a token.
    """

    def __init__(self, status: int) -> None:
        super().__init__(status, f"OpenF1 login failed (HTTP {status})")

    @property
    def rejected(self) -> bool:
        """True when OpenF1 said the login request itself is wrong (4xx but not 429).

        A second try with the same values cannot work. A 429, a 5xx or a bad
        200 body may pass on the next try.
        """
        return 400 <= self.status < 500 and self.status != 429


class OpenF1UnexpectedError(OpenF1Error):
    """A request failed in a way the client did not expect.

    The text holds the class name of the first error only: never its message,
    its arguments or its module. Those could hold a login or a token.
    """

    def __init__(self, class_name: str) -> None:
        super().__init__(f"OpenF1 request failed unexpectedly ({class_name})")
