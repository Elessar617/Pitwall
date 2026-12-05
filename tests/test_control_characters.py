"""Network text shows on every screen without a control character, and only cells.py builds a rich Text."""

import ast
import asyncio
import json
import shutil
import unicodedata
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from conftest import wrap_transport
from f1feed_fakes import Conn, WaitFor
from feed_live_fakes import NOW0, FakeStore, edited_snapshot_script, make_race, make_screen_rig, parts_of, show_tower
from live_screen_fakes import SESSION_ROW, OpenF1Server, SleepGate, build_app, open_live, wait_until
from textual.widgets import Static

from pitwall.api.jolpica import JolpicaClient
from pitwall.app import PitwallApp
from pitwall.cache.store import SeasonStore
from pitwall.config import AppConfig

SCREENS_DIR = Path(__file__).resolve().parents[1] / "src" / "pitwall" / "screens"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "jolpica"
# The value holds an OSC title command, a CSI color command and a C1 color command.
HOSTILE = "Mon\x1b]0;PWNED\x07\x1b[31m\x9b31mza"
CLEAN = "Mon]0;PWNED[31m31mza"
# A gap text longer than 16 characters is dropped, and HOSTILE is 20 characters long once cleaned. So the gap check
# uses this shorter value, which the tower must show without its control characters.
HOSTILE_GAP = "1\x1b]0;x\x07 LAP"
CLEAN_GAP = "1]0;x LAP"
# Keys of a Jolpica answer that show as text on a screen.
TEXT_KEYS = {
    "raceName",
    "circuitName",
    "locality",
    "country",
    "givenName",
    "familyName",
    "name",
    "nationality",
    "status",
}
JOLPICA_PAGES = ("driverstandings", "constructorstandings", "results", "drivers", "constructors")
WIZARD_PRESSES = ["enter", "2", "2", "enter", "1", "6", "enter", "1", "4"]


def lines_of(app) -> list[str]:
    """Return the rendered text lines of the active screen.

    The compositor is the only place that holds the final lines, and Textual has no public reader for it.
    """
    return [strip.text for strip in app.screen._compositor.render_strips()]


async def settled_lines(app, pilot) -> list[str]:
    """Return the rendered lines after a layout pass, because a table that gets its rows late has no height before it."""
    await pilot.pause()
    for widget in app.screen.query("*"):
        widget.refresh(layout=True)
    await pilot.pause()
    return lines_of(app)


def control_characters(lines: list[str]) -> list[str]:
    return sorted({ch for line in lines for ch in line if unicodedata.category(ch) == "Cc"})


def hostile_texts(node):
    """Return a copy of a Jolpica answer in which each displayed text holds the hostile value."""
    if isinstance(node, dict):
        return {k: HOSTILE if k in TEXT_KEYS and isinstance(v, str) else hostile_texts(v) for k, v in node.items()}
    if isinstance(node, list):
        return [hostile_texts(item) for item in node]
    return node


def season_app(db_conn) -> tuple[PitwallApp, JolpicaClient]:
    pages = {
        name: hostile_texts(json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8")))
        for name in ("races", *JOLPICA_PAGES)
    }

    def answer(request: httpx.Request) -> httpx.Response:
        name = next((n for n in ("/drivers/", "/constructors/", *JOLPICA_PAGES) if n in request.url.path), "races")
        return httpx.Response(200, json=pages[name.strip("/")])

    client = JolpicaClient(transport=wrap_transport(answer))
    return PitwallApp(config=AppConfig(season=2026), store=SeasonStore(db_conn, client)), client


@pytest.mark.parametrize("key", ["s", "n", "r", "p"], ids=["schedule", "standings", "results", "profiles"])
async def test_each_season_screen_shows_no_control_character(db_conn, key):
    app, client = season_app(db_conn)

    async with app.run_test(size=(200, 50)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.press(key)
        await app.workers.wait_for_complete()
        lines = await settled_lines(app, pilot)

    await client.aclose()
    assert control_characters(lines) == []
    assert any(CLEAN in line for line in lines)


def hostile_replay_folder(excerpt_dir: Path, folder: Path) -> Path:
    """Copy the recording and put the hostile value into a driver acronym and a tyre compound."""
    for source in excerpt_dir.iterdir():
        shutil.copy(source, folder / source.name)
    drivers = json.loads((folder / "drivers.json").read_text(encoding="utf-8"))
    drivers[0]["name_acronym"] = HOSTILE
    (folder / "drivers.json").write_text(json.dumps(drivers), encoding="utf-8")
    stints = json.loads((folder / "stints.json").read_text(encoding="utf-8"))
    stints[0]["compound"] = HOSTILE
    (folder / "stints.json").write_text(json.dumps(stints), encoding="utf-8")
    return folder


async def test_the_live_table_status_map_and_caption_show_no_control_character(injected_store, excerpt_dir, tmp_path):
    _conn, _client, store, _requests = injected_store
    folder = hostile_replay_folder(excerpt_dir, tmp_path)
    server = OpenF1Server(folder, session_row={**SESSION_ROW, "circuit_short_name": HOSTILE})
    gate = SleepGate()
    app = build_app(store, server, gate)
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await open_live(app, pilot)
            await wait_until(pilot, lambda: len(gate.history) >= 1, "first poll sleep")
            gate.release()
            await wait_until(pilot, lambda: len(gate.history) >= 2, "second poll sleep")
            lines = await settled_lines(app, pilot)
    finally:
        gate.release(10)

    assert control_characters(lines) == []
    assert sum(CLEAN in line for line in lines) >= 2


async def test_the_live_status_shows_no_control_character(injected_store, excerpt_dir):
    _conn, _client, store, _requests = injected_store
    row = {**SESSION_ROW, "session_name": HOSTILE, "date_start": "2026-05-24T22:00:00+00:00"}
    row["date_end"] = "2026-05-24T23:00:00+00:00"
    app = build_app(store, OpenF1Server(excerpt_dir, session_row=row), SleepGate())

    async with app.run_test(size=(120, 40)) as pilot:
        await open_live(app, pilot)
        await app.screen.workers.wait_for_complete()
        lines = await settled_lines(app, pilot)

    assert control_characters(lines) == []
    assert any(CLEAN in line and "has not started" in line for line in lines)


def hostile_feed_snapshot(result: dict) -> None:
    """Put HOSTILE into a driver acronym, a tyre compound and the session name, and a control text into a gap."""
    result["DriverList"]["1"]["Tla"] = HOSTILE
    result["TimingAppData"]["Lines"]["1"]["Stints"][-1]["Compound"] = HOSTILE
    result["TimingData"]["Lines"]["3"]["TimeDiffToFastest"] = HOSTILE_GAP
    result["TimingData"]["Lines"]["63"]["TimeDiffToFastest"] = HOSTILE
    result["SessionInfo"]["Name"] = HOSTILE


async def test_the_feed_tower_and_status_show_no_control_character():
    rig = make_screen_rig(Conn(script=edited_snapshot_script(hostile_feed_snapshot, WaitFor(asyncio.Event()))))

    async with rig.app.run_test(size=(120, 40)) as pilot:
        await show_tower(rig, pilot, 22)
        status, _table, _map = parts_of(rig)
        await wait_until(pilot, lambda: CLEAN in str(status.content), "the cleaned session name")
        lines = await settled_lines(rig.app, pilot)

    assert control_characters(lines) == []
    assert any(CLEAN in line and "Live · data to" in line for line in lines)
    assert any(CLEAN in line and "Live" not in line for line in lines)
    assert any(CLEAN_GAP in line for line in lines)


async def test_the_upcoming_text_of_the_feed_screen_shows_no_control_character():
    race = make_race(start=NOW0 + timedelta(days=2), race_name=HOSTILE, sessions={"fp2": NOW0 + timedelta(hours=1)})
    rig = make_screen_rig(store=FakeStore([race]))

    async with rig.app.run_test(size=(120, 40)) as pilot:
        await rig.app.workers.wait_for_complete()
        await pilot.pause()
        await pilot.press("l")
        status = rig.app.screen.query_one("#live-status", Static)
        await wait_until(pilot, lambda: "has not started" in str(status.content), "the upcoming text")
        lines = await settled_lines(rig.app, pilot)

    assert control_characters(lines) == []
    assert any(CLEAN in line and "has not started" in line for line in lines)


async def settled_until(app, pilot, predicate, what: str) -> list[str]:
    await wait_until(pilot, predicate, what)
    return await settled_lines(app, pilot)


async def test_the_game_form_plan_event_and_score_show_no_control_character(injected_store, excerpt_dir, tmp_path):
    _conn, _client, store, _requests = injected_store
    folder = hostile_replay_folder(excerpt_dir, tmp_path)
    gate = SleepGate()
    config = AppConfig(season=2026, replay_dir=str(folder), replay_speed=60.0)
    app = PitwallApp(config=config, store=store, replay_sleep=gate.sleep)
    seen: list[list[str]] = []

    async with app.run_test(size=(120, 40)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.press("g")
        seen.append(await settled_until(app, pilot, lambda: app.screen.query_one("#game-form").display, "form"))
        for key in WIZARD_PRESSES:
            await pilot.press(key)
        await pilot.press("enter")
        seen.append(await settled_until(app, pilot, lambda: len(gate.history) >= 1, "plan"))
        for _ in range(8):
            gate.release()
            await pilot.pause()
        await app.workers.wait_for_complete()
        seen.append(await settled_lines(app, pilot))
        gate.release(10)

    lines = [line for moment in seen for line in moment]
    assert control_characters(lines) == []
    assert sum(CLEAN in line for line in lines) >= 3


def test_only_cells_builds_a_rich_text():
    offenders = []
    for path in sorted(SCREENS_DIR.glob("*.py")):
        if path.name == "cells.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and ast.unparse(node.func) in ("Text", "rich.text.Text"):
                offenders.append(f"{path.name}:{node.lineno}")

    assert offenders == []
