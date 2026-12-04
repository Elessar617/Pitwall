"""An error text shows in a toast exactly as it is, and no control character reaches the terminal."""

import ast
from pathlib import Path

import httpx
import pytest
from conftest import wrap_transport
from textual.widgets._toast import Toast

from pitwall.api.jolpica import JolpicaClient
from pitwall.app import PitwallApp
from pitwall.cache.store import SeasonStore
from pitwall.config import AppConfig

SRC = Path(__file__).resolve().parents[1] / "src" / "pitwall"
# The texts that Textual would read as markup, and three that it reads as plain text.
TEXTS = {
    "closing_tag": "[/]",
    "style": "[bold]x[/bold]",
    "action": "[@click=app.quit]x[/]",
    "open_bracket": "[",
    "errno": "[Errno 8] nodename",
    "plain": "plain words",
}
# passes-by-design: these ids already show their text as it is, because no tag in them closes.
PASSES_BY_DESIGN = {"open_bracket", "errno", "plain"}
REPLAY_FILES = ["laps", "intervals", "position", "stints", "pit", "race_control"]


def toast_texts(app) -> list[str]:
    """Return the rendered text of each toast on the screen."""
    return [toast.render().plain for toast in app.screen.query(Toast)]


async def season_failing_with(db_conn, text: str) -> tuple[bool, list[str]]:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(text, request=request)

    client = JolpicaClient(transport=wrap_transport(refuse))
    app = PitwallApp(config=AppConfig(season=2026), store=SeasonStore(db_conn, client))
    async with app.run_test(notifications=True) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        state = (app.is_running, toast_texts(app))
    await client.aclose()
    return state


@pytest.mark.parametrize("case", TEXTS)
async def test_a_failed_season_load_shows_its_error_text_as_it_is(db_conn, case):
    text = TEXTS[case]

    is_running, toasts = await season_failing_with(db_conn, text)

    assert is_running
    assert [toast for toast in toasts if text in toast] == toasts
    assert len(toasts) == 1


def make_replay_folder(tmp_path: Path) -> Path:
    """Make a replay folder below the directories '[' and ']', so its path holds the text '[/]'."""
    folder = tmp_path / "[" / "]" / "replay"
    folder.mkdir(parents=True)
    # A directory in place of drivers.json makes the read fail with an OSError that names the path.
    (folder / "drivers.json").mkdir()
    for name in REPLAY_FILES:
        (folder / f"{name}.json").write_text("[]", encoding="utf-8")
    return folder


async def test_the_live_screen_shows_its_error_text_as_it_is(injected_store, tmp_path):
    _conn, _client, store, _requests = injected_store
    folder = make_replay_folder(tmp_path)
    app = PitwallApp(config=AppConfig(season=2026, replay_dir=str(folder)), store=store)

    async with app.run_test(notifications=True) as pilot:
        await app.workers.wait_for_complete()
        await pilot.press("l")
        await app.screen.workers.wait_for_complete()
        await pilot.pause()
        toasts = toast_texts(app)

    assert app.return_code in (None, 0)
    assert len(toasts) == 1
    assert str(folder / "drivers.json") in toasts[0]


async def test_a_toast_shows_no_control_character(injected_store):
    _conn, _client, store, _requests = injected_store
    app = PitwallApp(config=AppConfig(season=2026), store=store)

    async with app.run_test(notifications=True) as pilot:
        await app.workers.wait_for_complete()
        app.show_error("a\x1b]0;PWNED\x07b\x9b31mc\x00d")
        await pilot.pause()
        toasts = toast_texts(app)

    assert toasts == ["a]0;PWNEDb31mcd"]


def notify_calls(path: Path) -> list[ast.Call]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "notify"
    ]


def turns_markup_off(call: ast.Call) -> bool:
    return any(
        keyword.arg == "markup" and isinstance(keyword.value, ast.Constant) and keyword.value.value is False
        for keyword in call.keywords
    )


def test_each_notify_call_turns_markup_off():
    calls = {path.relative_to(SRC).as_posix(): notify_calls(path) for path in sorted(SRC.rglob("*.py"))}
    found = {name for name, found_calls in calls.items() if found_calls}
    loose = [
        f"{name}:{call.lineno}"
        for name, found_calls in calls.items()
        for call in found_calls
        if not turns_markup_off(call)
    ]

    assert {"app.py", "screens/results.py", "screens/profiles.py", "screens/strategy.py"} <= found
    assert loose == []
