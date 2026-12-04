"""The control-character filter lives in pitwall.textsafe, and the screens keep their old name for it."""

from pitwall import textsafe
from pitwall.screens import cells


def test_cells_without_control_is_the_textsafe_function():
    assert cells.without_control is textsafe.without_control


def test_without_control_removes_commands_and_keeps_printable_text_tab_and_line_feed():
    assert textsafe.without_control("a\x1b[31mb\x00c\x7fd\x85e\tf\ng") == "a[31mbcde\tf\ng"
