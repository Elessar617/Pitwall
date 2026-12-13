"""The control-character filter lives in pitwall.textsafe, and the screens keep their old name for it."""

import unicodedata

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


def test_without_format_removes_exactly_the_cf_code_points():
    wrong = [
        code_point
        for code_point in range(0x110000)
        if (textsafe.without_format(chr(code_point)) == "") != (unicodedata.category(chr(code_point)) == "Cf")
    ]

    assert wrong == []


def test_without_format_keeps_the_other_characters_in_order():
    assert textsafe.without_format("a\u200db\u00adc\ufeffd e\u0301") == "abcd e\u0301"


@pytest.mark.parametrize("lead", [" ", "\x00", " \x00\t\n\x1b"], ids=["spaces", "nul", "mix"])
@pytest.mark.parametrize("fold", [False, True], ids=["plain", "fold"])
def test_leading_white_space_and_controls_do_not_count_toward_the_cap(lead, fold):
    padded = (lead * 128)[:128] + "VER"

    assert textsafe.clean_text(padded, 64, fold=fold) == "VER"
    assert textsafe.clean_text((lead * textsafe.SCAN_CHARS)[: textsafe.SCAN_CHARS] + "VER", 64, fold=fold) is None


def test_clean_text_cuts_to_the_limit_after_the_clean_up_and_returns_none_for_empty_or_other_values():
    assert textsafe.clean_text("  abcdef  ", 3) == "abc"
    assert textsafe.clean_text("a\n  b", 10, fold=True) == "a b"
    assert textsafe.clean_text("a\n  b", 10) == "a\n  b"
    assert textsafe.clean_text("  \x00 ", 10) is None
    assert [textsafe.clean_text(value, 10) for value in (None, 7, b"abc", ["a"])] == [None] * 4


def test_clean_text_reads_at_most_scan_chars():
    assert textsafe.SCAN_CHARS == 1_024
    assert textsafe.clean_text("a" * textsafe.SCAN_CHARS + "b" * 5, 5000) == "a" * textsafe.SCAN_CHARS
    assert textsafe.clean_text("a" * 10**6, 64) == "a" * 64


def test_clean_text_removes_each_format_character():
    wrong = [
        code_point
        for code_point in range(0xE01F0)
        if unicodedata.category(chr(code_point)) == "Cf" and textsafe.clean_text(f"A{chr(code_point)}B", 64) != "AB"
    ]

    assert wrong == []
    assert textsafe.clean_text("A\u200fB\u00adC", 64, fold=True) == "ABC"


DROPPED = [0x0001, 0x007F, 0x0090, 0x200B, 0x200E, 0xFEFF, 0x2066, 0xE0001]


@pytest.mark.parametrize("code_point", DROPPED, ids=lambda cp: f"U+{cp:04X}")
def test_a_dropped_character_between_spaces_leaves_one_space(code_point):
    assert textsafe.clean_text(f"a {chr(code_point)} b", 64, fold=True) == "a b"


# These code points are white space for str.split and also control characters, so a folded text keeps two words.
SPLITTING_CONTROLS = [0x1C, 0x1D, 0x1E, 0x1F, 0x85, 0x2028, 0x2029]


@pytest.mark.parametrize("code_point", SPLITTING_CONTROLS, ids=lambda cp: f"U+{cp:04X}")
def test_a_white_space_control_still_splits_two_words(code_point):
    assert textsafe.clean_text(f"a{chr(code_point)}b", 64, fold=True) == "a b"


def test_a_dropped_character_inside_a_word_joins_it_and_a_run_of_them_leaves_one_space():
    assert textsafe.clean_text("a​b", 64, fold=True) == "ab"
    assert textsafe.clean_text("a ​\x01﻿ ‎ b", 64, fold=True) == "a b"
    assert textsafe.clean_text("a ​ b", 64) == "a  b"
