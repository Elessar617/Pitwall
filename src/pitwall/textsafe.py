"""Control-character removal for text that comes from outside the program."""

# Invariant: this table lists each code point that a terminal can read as a command.
# They are C0 without tab and line feed, DEL, and C1. Deleting them leaves every printable character.
_CONTROL_CODE_POINTS = dict.fromkeys([*range(0x00, 0x09), *range(0x0B, 0x20), *range(0x7F, 0xA0)])


def without_control(text: str) -> str:
    """Remove each control character from a text, and keep tab, line feed and all printable characters."""
    return text.translate(_CONTROL_CODE_POINTS)
