# ruff: noqa: RUF001 - pinned status literals contain the multiplication sign

import sys
import unicodedata

import pytest
from rich._unicode_data._versions import VERSIONS
from rich.cells import cell_len, get_character_cell_size

from pitwall.screens import live_status

DATA_TIME = "20:32:29 UTC"


def test_the_module_holds_only_the_map_caption():
    own_names = {
        name
        for name, value in vars(live_status).items()
        if not name.startswith("_") and getattr(value, "__module__", None) == live_status.__name__
    }

    assert own_names == {"map_caption"}


@pytest.mark.parametrize(
    ("status_base", "label", "expected"),
    [
        ("Live · data to 20:32:29 UTC", "Silverstone", "Silverstone · 20:32:29 UTC"),
        ("Live · data to 20:32:29 UTC · retrying (2)", None, "20:32:29 UTC"),
        ("Replay ×60 · 20:30:00 UTC", "Montreal", "Montreal · 20:30:00 UTC"),
        ("Live · data to 20:32:29 UTC", "", "20:32:29 UTC"),
        ("Live: Race — waiting for data…", "Silverstone", ""),
        ("", "Silverstone", ""),
    ],
)
def test_map_caption_joins_label_and_data_time(status_base, label, expected):
    assert live_status.map_caption(status_base, label) == expected


# The time and the separator take 15 of the 52 cells, so 37 cells remain for the label.
LONG_LABELS = {
    "37 cells stay whole": ("N" * 37, "N" * 37),
    "38 cells are cut": ("N" * 38, "N" * 36 + "\u2026"),
    "the longest feed name": ("N" * 64, "N" * 36 + "\u2026"),
    "a real long name": ("Autodromo Internazionale Enzo e Dino Ferrari", "Autodromo Internazionale Enzo e Dino\u2026"),
    "a real name with accents stays whole": (
        "Aut\u00f3dromo Jos\u00e9 Carlos Pace",
        "Aut\u00f3dromo Jos\u00e9 Carlos Pace",
    ),
}


@pytest.mark.parametrize(("label", "shown"), LONG_LABELS.values(), ids=LONG_LABELS.keys())
def test_map_caption_cuts_a_long_label_and_keeps_the_time(label, shown):
    caption = live_status.map_caption(f"Live · data to {DATA_TIME}", label)

    assert caption == f"{shown} · {DATA_TIME}"
    assert cell_len(caption) <= live_status.CAPTION_CELLS == 52


# Textual and a terminal can count the cells of the first four labels in two ways, or draw them in two orders.
LATIN_LABELS = {
    "skin tones of emojis": ("x" + "\U0001f3fd" * 63, "x"),
    "Hangul fillers": ("\u3164" * 64, None),
    "right-to-left letters": ("\u05d0\u05d1\u05d2", None),
    "wide letters between Latin words": ("Suzuka \u9234\u9e7f Circuit", "Suzuka Circuit"),
    "a wide dot that joins two words": ("Spa\u30fbFrancorchamps", "Spa Francorchamps"),
    "control characters": ("\x1b\x07 \n", None),
    "an accent after its letter": ("Jose\u0301 Carlos Pace", "Jos\u00e9 Carlos Pace"),
    "typographic punctuation": ("Circuit de l\u2019Europe \u2013 Valencia", "Circuit de l\u2019Europe \u2013 Valencia"),
    "a letter with two accents": ("H\u1ed9i An", "H\u1ed9i An"),
}


@pytest.mark.parametrize(("label", "shown"), LATIN_LABELS.values(), ids=LATIN_LABELS.keys())
def test_map_caption_shows_the_latin_text_of_a_label(label, shown):
    caption = live_status.map_caption(f"Live · data to {DATA_TIME}", label)

    assert caption == (f"{shown} · {DATA_TIME}" if shown else DATA_TIME)


def test_each_character_that_a_label_keeps_is_one_cell_from_left_to_right():
    kept = [char for char in map(chr, range(sys.maxunicode + 1)) if not live_status._OTHER_TEXT.match(char)]

    assert {"A", "\u00e9", "\u2026"} <= set(kept)
    for version in VERSIONS:
        assert {get_character_cell_size(char, version) for char in kept} == {1}
    assert {unicodedata.bidirectional(char) for char in kept}.isdisjoint({"R", "AL", "AN", "NSM", "BN"})
