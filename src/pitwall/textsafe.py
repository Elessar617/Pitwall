"""Control-character removal for text that comes from outside the program."""

import unicodedata

# Invariant: this table lists each code point that a terminal can read as a command, or that can spoof or break a row.
# - C0 without tab and line feed, DEL, and C1: a terminal reads them as commands.
# - U+D800 to U+DFFF: a lone surrogate (a JSON escape such as \ud800) makes a UTF-8 write raise.
# - U+2028 and U+2029: line and paragraph separators can fake a new row.
# - U+202A to U+202E and U+2066 to U+2069: bidirectional controls can reorder the text of a row.
# Deleting them leaves every printable character. `without_control` keeps tab and line feed, because the product
# record parser reads them as data.
# `clean_text` is the rule for a one-line text of a table cell: it removes these code points, then each format
# character (category Cf, such as the marks that reorder text), and with `fold` it makes one space of each run of
# white space, so a cell holds no line break and no tab. With `fold` the removal comes before the fold, so a removed
# character between two spaces leaves one space. A control character that is also white space for `str.split`
# (U+001C to U+001F, U+0085, U+2028, U+2029) first becomes a space, so it still splits two words.
_CONTROL_CODE_POINTS = dict.fromkeys(
    [
        *range(0x00, 0x09),
        *range(0x0B, 0x20),
        *range(0x7F, 0xA0),
        *range(0xD800, 0xE000),
        0x2028,
        0x2029,
        *range(0x202A, 0x202F),
        *range(0x2066, 0x206A),
    ]
)
# The code points of the table above that `str.split` reads as white space. A folded text turns each into a space.
_SPLITTING_CONTROLS = {code_point: " " for code_point in _CONTROL_CODE_POINTS if chr(code_point).isspace()}


def without_control(text: str) -> str:
    """Remove each control character from a text, and keep tab, line feed and all printable characters."""
    return text.translate(_CONTROL_CODE_POINTS)


# Bound: one value is read for at most this many raw characters, so leading white space and control characters
# up to this count do not use the cap of the text. A longer lead gives no text.
SCAN_CHARS = 1_024


def without_format(text: str) -> str:
    """Remove each format character (Unicode category Cf): joiners, bidirectional marks, tags and the soft hyphen."""
    return "".join(char for char in text if unicodedata.category(char) != "Cf")


def clean_text(value: object, limit: int, *, fold: bool = False) -> str | None:
    """Return a feed text with no control and no format character, trimmed and cut to `limit`, or None for an
    empty or non-text value.

    Only the first SCAN_CHARS characters are read, and the cut to `limit` comes after the removal of white space,
    control characters and format characters. With `fold` each run of white space (the set of `str.split`) becomes
    one space after that removal, so a removed character leaves no second space.
    """
    if not isinstance(value, str):
        return None
    head = value[:SCAN_CHARS]
    if fold:
        # A control character that splits words becomes a space first. The removal then drops the rest, and the fold follows.
        head = head.translate(_SPLITTING_CONTROLS)
    cleaned = without_format(without_control(head))
    cleaned = " ".join(cleaned.split()) if fold else cleaned
    cleaned = cleaned.strip()[:limit]
    return cleaned or None
