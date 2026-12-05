from pitwall.errors import DataParseError


class OpenF1Error(Exception):
    """Base exception for all OpenF1-related errors."""


class ReplayDataError(OpenF1Error):
    """Exception raised when loading or parsing replay data fails."""


class OpenF1DataError(DataParseError, OpenF1Error):
    """Parse failure in an OpenF1 payload — a member of BOTH error taxonomies.

    Bridges the shared coercion boundary (which raises DataParseError, a
    JolpicaError) into the OpenF1 family so per-stream containment that
    catches OpenF1Error also contains malformed live data.
    """
