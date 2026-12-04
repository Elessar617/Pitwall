"""Control-character removal for text that comes from outside the program."""

# Invariant: this table lists each code point that a terminal can read as a command, or that can spoof or break a row.
# - C0 without tab and line feed, DEL, and C1: a terminal reads them as commands.
# - U+D800 to U+DFFF: a lone surrogate (a JSON escape such as \ud800) makes a UTF-8 write raise.
# - U+2028 and U+2029: line and paragraph separators can fake a new row.
# - U+202A to U+202E and U+2066 to U+2069: bidirectional controls can reorder the text of a row.
# Deleting them leaves every printable character.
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


def without_control(text: str) -> str:
    """Remove each control character from a text, and keep tab, line feed and all printable characters."""
    return text.translate(_CONTROL_CODE_POINTS)
