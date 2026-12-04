"""Shared cell formatting primitives."""

import rich.text

from pitwall.textsafe import without_control

EM_DASH = "—"


def format_points(points: float) -> str:
    """Locale-free championship points: whole floats drop the trailing .0.

    >>> format_points(156.0)
    '156'
    >>> format_points(7.5)
    '7.5'
    """
    return str(int(points)) if points == int(points) else str(points)


def plain_text(value: str, style: str = "") -> rich.text.Text:
    """Return a rich Text of the value without control characters, so it is never read as markup or as a command.

    This is the only place in the screens that builds a rich Text from a text.
    """
    return rich.text.Text(without_control(value), style=style)


def safe_row(row: tuple) -> tuple:
    """Wrap string cells in plain_text so API data never parses as markup (SEC-1).

    Text stringifies to the plain value, so pinned str(cell) contracts survive.
    """
    return tuple(plain_text(cell) if isinstance(cell, str) else cell for cell in row)
