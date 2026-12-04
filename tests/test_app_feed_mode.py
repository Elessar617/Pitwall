"""AppConfig.live_source and the install of the feed screen as the `live` screen (SPEC 23, criterion 30)."""

from typing import Any

import pytest

from pitwall.app import PitwallApp
from pitwall.config import AppConfig
from pitwall.feedsource import FeedOptions
from pitwall.screens.feed_live import FeedLiveScreen
from pitwall.screens.live_timing import LiveTimingScreen


def test_live_source_accepts_two_values_and_rejects_others():
    assert AppConfig(season=2026).live_source == "openf1"
    assert AppConfig(season=2026, live_source="openf1").live_source == "openf1"
    assert AppConfig(season=2026, live_source="feed").live_source == "feed"
    for bad in ("", "Feed", "FEED", "openf1 ", "other", None, 1, b"feed"):
        fields: dict[str, Any] = {"live_source": bad}
        with pytest.raises(ValueError, match="live_source"):
            AppConfig(season=2026, **fields)


def test_feed_mode_installs_the_feed_screen_for_live():
    options = FeedOptions()
    app = PitwallApp(AppConfig(season=2026, live=True, live_source="feed"), feed_options=options)

    screen = app.get_screen("live")

    assert isinstance(screen, FeedLiveScreen)
    assert screen._options is options
    assert app.feed_options is options
    assert app.get_screen("live") is screen


def test_feed_mode_without_options_gives_the_screen_the_default_options():
    app = PitwallApp(AppConfig(season=2026, live=True, live_source="feed"))

    screen = app.get_screen("live")

    assert app.feed_options is None
    assert isinstance(screen, FeedLiveScreen)
    assert screen._options == FeedOptions()


def test_openf1_mode_keeps_the_legacy_live_screen():
    app = PitwallApp(AppConfig(season=2026, live=True), feed_options=FeedOptions())

    screen = app.get_screen("live")

    assert type(screen) is LiveTimingScreen
    assert not isinstance(screen, FeedLiveScreen)


def test_each_app_gets_its_own_feed_screen():
    config = AppConfig(season=2026, live=True, live_source="feed")

    assert PitwallApp(config).get_screen("live") is not PitwallApp(config).get_screen("live")
