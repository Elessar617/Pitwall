"""The live screen follows config.live alone: AppConfig has no live_source, and the app takes no OpenF1 argument."""

import dataclasses
import inspect
from pathlib import Path
from typing import Any

import pytest

import pitwall.config
from pitwall.app import PitwallApp
from pitwall.cli import build_app, main
from pitwall.config import AppConfig
from pitwall.feedsource import FeedOptions
from pitwall.screens.feed_live import FeedLiveScreen
from pitwall.screens.live_timing import LiveTimingScreen


def test_app_config_has_no_live_source():
    removed_field: dict[str, Any] = {"live_source": "feed"}

    with pytest.raises(TypeError, match="live_source"):
        AppConfig(season=2026, **removed_field)

    assert "live_source" not in {field.name for field in dataclasses.fields(AppConfig)}
    assert not hasattr(pitwall.config, "LIVE_SOURCES")


def test_the_base_screen_has_no_live_worker():
    with pytest.raises(NotImplementedError, match="FeedLiveScreen"):
        LiveTimingScreen()._live_worker()

    assert FeedLiveScreen._live_worker is not LiveTimingScreen._live_worker


def test_feed_mode_installs_the_feed_screen_for_live():
    options = FeedOptions()
    app = PitwallApp(AppConfig(season=2026, live=True), feed_options=options)

    screen = app.get_screen("live")

    assert isinstance(screen, FeedLiveScreen)
    assert screen._options is options
    assert app.feed_options is options
    assert app.get_screen("live") is screen


def test_feed_mode_without_options_gives_the_screen_the_default_options():
    app = PitwallApp(AppConfig(season=2026, live=True))

    screen = app.get_screen("live")

    assert app.feed_options is None
    assert isinstance(screen, FeedLiveScreen)
    assert screen._options == FeedOptions()


@pytest.mark.parametrize("replay", [False, True], ids=["no-flags", "replay-dir"])
def test_a_config_without_live_keeps_the_base_screen(replay, tmp_path: Path):
    config = AppConfig(season=2026, replay_dir=str(tmp_path) if replay else None)

    screen = PitwallApp(config).get_screen("live")

    assert type(screen) is LiveTimingScreen


def test_each_app_gets_its_own_feed_screen():
    config = AppConfig(season=2026, live=True)

    assert PitwallApp(config).get_screen("live") is not PitwallApp(config).get_screen("live")


def test_the_app_takes_no_openf1_argument():
    app_parameters = inspect.signature(PitwallApp.__init__).parameters

    assert [name for name in app_parameters if name.startswith("openf1_")] == []
    assert list(inspect.signature(build_app).parameters) == ["args"]
    assert list(inspect.signature(main).parameters) == ["argv"]
