"""The control-character filter lives in pitwall.textsafe, and the screens keep their old name for it."""

import pytest

from pitwall import textsafe
from pitwall.screens import cells


def test_cells_without_control_is_the_textsafe_function():
    assert cells.without_control is textsafe.without_control


def test_without_control_removes_commands_and_keeps_printable_text_tab_and_line_feed():
    assert textsafe.without_control("a\x1b[31mb\x00c\x7fd\x85e\tf\ng") == "a[31mbcde\tf\ng"


# A lone surrogate breaks a UTF-8 write. The bidi controls and the line separators can spoof the order or the lines of a row.
SPOOFING_CODE_POINTS = [0xD800, 0xDBFF, 0xDC00, 0xDFFF, 0x2028, 0x2029, *range(0x202A, 0x202F), *range(0x2066, 0x206A)]


@pytest.mark.parametrize("code_point", SPOOFING_CODE_POINTS, ids=lambda cp: f"U+{cp:04X}")
def test_without_control_removes_surrogates_bidi_controls_and_line_separators(code_point):
    assert textsafe.without_control(f"a{chr(code_point)}b") == "ab"


@pytest.mark.parametrize("text", ["\u202f", "\u2065", "\u206a", "\u2027", "\u2030", "\ud7ff", "\ue000"])
def test_without_control_keeps_the_neighbours_of_each_removed_range(text):
    assert textsafe.without_control(text) == text
