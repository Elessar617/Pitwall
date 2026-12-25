"""The dev log names each custom widget of the app, and the app has no stylesheet file."""

import importlib
import pkgutil
import re
from pathlib import Path

from textual.app import App
from textual.containers import Horizontal
from textual.screen import Screen
from textual.widget import Widget
from textual.widgets import Static

import pitwall
from pitwall.screens.live_timing import LiveBody, MapPane

ROOT = Path(__file__).resolve().parents[1]
ITEM = re.compile(r"^- \*\*No custom widgets, no stylesheet files\.\*\*.*(?:\n  .*)*", re.MULTILINE)


def _classes(base: type) -> list[type]:
    """Return each class of pitwall that comes from `base`, at each level."""
    for module in pkgutil.walk_packages(pitwall.__path__, "pitwall."):
        importlib.import_module(module.name)
    found, todo = [], [base]
    # Loop bound: each class has a finite number of subclasses, and no class is below itself.
    while todo:
        for cls in todo.pop().__subclasses__():
            todo.append(cls)
            if cls.__module__.startswith("pitwall."):
                found.append(cls)
    return found


def _item() -> str:
    (item,) = ITEM.findall((ROOT / "www" / "dev-log.md").read_text(encoding="utf-8"))
    return " ".join(item.split())


def test_the_dev_log_names_each_custom_widget():
    # Textual counts a screen as a widget too. The item is about the parts of a screen.
    widgets = sorted(cls.__name__ for cls in _classes(Widget) if not issubclass(cls, Screen))

    assert widgets == ["LiveBody", "MapPane"]
    assert [name for name in widgets if f"`{name}`" not in _item()] == []
    assert "Up to `v0.3.0`" in _item()
    assert "This changed in v0.5.0: the Live screen has two small custom widgets." in _item()
    assert (MapPane.__base__, LiveBody.__base__) == (Static, Horizontal)
    assert "`MapPane` is a `Static` that draws the map for its own height" in _item()
    assert "`LiveBody` is the row of tower and map, which tells the screen when its size changes." in _item()


def test_the_dev_log_says_that_there_are_no_stylesheet_files():
    # A screen or an app loads a stylesheet file through CSS_PATH.
    loaders = _classes(Screen) + _classes(App)

    assert loaders
    assert [cls.__name__ for cls in loaders if cls.__dict__.get("CSS_PATH")] == []
    assert list((ROOT / "src").rglob("*.tcss")) == []
    assert "There are still no stylesheet files." in _item()
