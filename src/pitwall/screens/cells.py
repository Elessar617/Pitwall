"""Shared cell formatting primitives."""

EM_DASH = "—"

# Invariant: this table lists each code point that a terminal can read as a command.
# They are C0 without tab and line feed, DEL, and C1. Deleting them leaves every printable character.
_CONTROL_CODE_POINTS = dict.fromkeys([*range(0x00, 0x09), *range(0x0B, 0x20), *range(0x7F, 0xA0)])


def format_points(points: float) -> str:
    """Locale-free championship points: whole floats drop the trailing .0.

    >>> format_points(156.0)
    '156'
    >>> format_points(7.5)
    '7.5'
    """
    return str(int(points)) if points == int(points) else str(points)


def without_control(text: str) -> str:
    """Remove each control character from a text, and keep tab, line feed and all printable characters."""
    return text.translate(_CONTROL_CODE_POINTS)


def safe_row(row: tuple) -> tuple:
    """Wrap string cells in rich Text so API data never parses as markup (SEC-1).

    Text stringifies to the plain value, so pinned str(cell) contracts survive.
    """
    import rich.text

    return tuple(rich.text.Text(cell) if isinstance(cell, str) else cell for cell in row)
