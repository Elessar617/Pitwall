# ruff: noqa: RUF001 - pinned status literals contain the multiplication sign

import pytest

from pitwall.screens import live_status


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
