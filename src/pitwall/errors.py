from collections.abc import Callable
from typing import Any

# Bound: a network value in an error text has at most this many characters. The longest real value has 173.
MAX_VALUE_CHARS = 200
_CUT_MARK = "..."
_TOO_DEEP_MARK = "<nested too deep>"


def value_text(value: Any, write: Callable[[Any], str] = str) -> str:
    """Return write(value), or a fixed short text when write refuses the value with RecursionError.

    From Python 3.14 on, json.loads accepts more levels than str and repr can write. This function contains the
    RecursionError of such a value, so the typed error that needs the text still leaves the parser.
    """
    try:
        return write(value)
    except RecursionError:
        return _TOO_DEEP_MARK


def _clip_value(text: str) -> str:
    """Return the text as it is, or its escaped form when it is not printable, cut to MAX_VALUE_CHARS characters.

    A cut text has its first 197 characters and three dots. The escape looks at the first 201 characters only,
    so the cost does not grow with the value, and no control character of a network value reaches a log.
    """
    head = text[: MAX_VALUE_CHARS + 1]
    if not head.isprintable():
        head = repr(head)
    if len(head) <= MAX_VALUE_CHARS:
        return head
    return head[: MAX_VALUE_CHARS - len(_CUT_MARK)] + _CUT_MARK


class JolpicaError(Exception):
    """Base exception for all Jolpica-related errors."""


class JolpicaHttpError(JolpicaError):
    """Exception raised for non-200/non-429 HTTP responses from the Jolpica API."""

    def __init__(self, status: int) -> None:
        super().__init__(f"HTTP request failed with status: {status}")
        self.status = status


class JolpicaNetworkError(JolpicaError):
    """Exception raised for transport-level errors when communicating with the Jolpica API."""

    def __init__(self, cause: Exception | str | None = None) -> None:
        if cause:
            super().__init__(f"Transport error communicating with Jolpica API: {cause}")
        else:
            super().__init__("Transport error communicating with Jolpica API")


class RateLimitedError(JolpicaError):
    """Exception raised when the client is rate-limited (HTTP 429) after all retry attempts are exhausted."""

    def __init__(self) -> None:
        super().__init__("Rate limit exceeded after maximum retry attempts.")


class DataParseError(JolpicaError):
    """Exception raised when payload validation, coercion, or envelope structure checks fail."""

    def __init__(self, message: str = "Data parse error") -> None:
        super().__init__(message)

    @classmethod
    def missing_envelope(cls) -> "DataParseError":
        return cls("Missing 'MRData' envelope in payload")

    @classmethod
    def missing_table(cls, table_key: str) -> "DataParseError":
        return cls(f"Missing '{table_key}' in MRData envelope")

    @classmethod
    def expected_list(cls, list_key: str, got_type: str) -> "DataParseError":
        return cls(f"Expected list for '{list_key}', got {got_type}")

    @classmethod
    def expected_dict(cls, entity: str) -> "DataParseError":
        return cls(f"Expected dictionary for {entity}")

    @classmethod
    def missing_field(cls, entity: str, field: str) -> "DataParseError":
        return cls(f"Missing required {entity} field: '{field}'")

    @classmethod
    def present_but_falsey_session(cls, key: str, val: Any) -> "DataParseError":
        return cls(f"Present-but-falsey session block for '{key}': {_clip_value(value_text(val))}")

    @classmethod
    def expected_dict_for_session(cls, key: str, got_type: str) -> "DataParseError":
        return cls(f"Expected dict for session block '{key}', got {got_type}")

    @classmethod
    def malformed_dob(cls, value: Any) -> "DataParseError":
        return cls(f"Malformed dateOfBirth: '{_clip_value(value_text(value))}'")

    @classmethod
    def malformed_coercion(cls, type_name: str, field: str, val: Any) -> "DataParseError":
        if type_name == "datetime":
            return cls(f"Malformed datetime for field '{field}': {_clip_value(value_text(val))}")
        return cls(f"Malformed {type_name} value for field '{field}': {_clip_value(value_text(val))}")

    @classmethod
    def invalid_json(cls) -> "DataParseError":
        return cls("Invalid JSON response body")

    @classmethod
    def body_too_large(cls, limit: int) -> "DataParseError":
        return cls(f"Response body is over {limit} bytes")

    @classmethod
    def malformed_total(cls, cause: Exception) -> "DataParseError":
        return cls(f"Malformed or missing total in MRData envelope: {cause}")

    @classmethod
    def pagination_overflow(cls, total: int, records_count: int) -> "DataParseError":
        shown = _clip_value(value_text(total))
        return cls(f"Pagination overflow: MRData total ({shown}) exceeds returned records ({records_count})")

    @classmethod
    def expected_dict_with_time(cls, entity: str) -> "DataParseError":
        return cls(f"Expected dictionary with 'time' for {entity}")

    @classmethod
    def expected_constructors_list(cls) -> "DataParseError":
        return cls("Expected list for Constructors in DriverStanding")

    @classmethod
    def missing_container(cls, container: str, parent: str) -> "DataParseError":
        return cls(f"Missing '{container}' in {parent}")

    @classmethod
    def expected_list_for(cls, field: str) -> "DataParseError":
        return cls(f"Expected list for '{field}'")

    @classmethod
    def expected_circuit_location(cls) -> "DataParseError":
        return cls("Expected dictionary for Circuit Location")

    @classmethod
    def missing_circuit_location_field(cls, field: str) -> "DataParseError":
        return cls(f"Missing required Circuit Location field: '{field}'")

    @classmethod
    def expected_fastest_lap_time_dict(cls) -> "DataParseError":
        return cls("Expected dictionary with 'time' for FastestLap Time")

    @classmethod
    def expected_race_result_time_dict(cls) -> "DataParseError":
        return cls("Expected dictionary for RaceResult Time")

    @classmethod
    def expected_standings_lists_entry(cls) -> "DataParseError":
        return cls("Expected dictionary for StandingsLists entry")

    @classmethod
    def expected_race_entry(cls) -> "DataParseError":
        return cls("Expected dictionary for Race entry")

    @classmethod
    def invalid_required_string(cls, field: str, val: Any) -> "DataParseError":
        return cls(f"Field '{field}' must be a non-empty string, got {_clip_value(value_text(val, repr))}")
