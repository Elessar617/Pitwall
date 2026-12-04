"""Tests for shared cell formatting primitives."""

import pytest

from pitwall.screens import cells
from pitwall.screens.cells import EM_DASH, format_points


def test_format_points_returns_expected_strings_for_pinned_literals():
    # Arrange
    # (Inputs are pinned float values)

    # Act & Assert
    assert format_points(156.0) == "156"
    assert format_points(90.0) == "90"
    assert format_points(0.0) == "0"
    assert format_points(7.5) == "7.5"
    assert format_points(33.5) == "33.5"


def test_em_dash_value_is_unicode_em_dash():
    # Arrange
    # (No arrangement needed)

    # Act
    val = EM_DASH

    # Assert
    assert val == "—"


# Each code point that a terminal may read as a command: C0 without tab and line feed, DEL, and C1.
CONTROL_CODE_POINTS = [*range(0x00, 0x09), *range(0x0B, 0x20), *range(0x7F, 0xA0)]
KEPT = ["\t", "\n", "plain text", "Pérez", "\U0001f3ce", "[bold]x[/bold]", " ", "\xa0", "\xa1"]


def test_there_are_63_control_code_points():
    assert len(CONTROL_CODE_POINTS) == 63


@pytest.mark.parametrize("code_point", CONTROL_CODE_POINTS, ids=lambda cp: f"U+{cp:04X}")
def test_without_control_removes_each_control_character_and_keeps_the_rest(code_point):
    assert cells.without_control(f"a{chr(code_point)}b") == "ab"


def test_without_control_removes_a_lone_surrogate():
    # The old table kept U+D800 (it was in KEPT). It breaks a UTF-8 write, so the table now removes it.
    assert cells.without_control("a\ud800b") == "ab"


@pytest.mark.parametrize("text", KEPT, ids=lambda text: ascii(text))
def test_without_control_keeps_tab_line_feed_and_printable_text(text):
    assert cells.without_control(text) == text


def test_plain_text_keeps_the_style():
    text = cells.plain_text("Mon\x1b[31mza", style="bold red")

    assert text.plain == "Mon[31mza"
    assert text.style == "bold red"
