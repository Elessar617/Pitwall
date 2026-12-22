"""A damaged recording file ends in a typed error or a recorded gap, and never in a raw error."""

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from deep_json import OPEN_LIST, OPEN_OBJECT
from live_timing_fakes import SleepGate as TickGate
from test_strategy import SleepGate, goto_game, make_app, settle, widgets
from textual.widgets import Static

from pitwall.app import PitwallApp
from pitwall.config import AppConfig
from pitwall.openf1.errors import ReplayDataError
from pitwall.openf1.location import load_location, load_location_all
from pitwall.openf1.replay import load_session

STREAM_FILES = ["drivers", "stints", "laps", "position", "intervals", "pit", "race_control"]
# Each body builder makes its bytes in the test: no large fixture is stored.
BODIES = {
    "deep_list": lambda: OPEN_LIST.encode("ascii"),
    "deep_object": lambda: OPEN_OBJECT.encode("ascii"),
    "bad_utf8": lambda: b"\xff\xfe[]",
    "digits": lambda: b"1" * 5000,
}
LOAD_FAILED = "Replay unavailable — failed to load replay data."
GAME_LOAD_FAILED = "Strategy game unavailable — failed to load replay data."
D1, D2, D3 = (f"2026-05-24T20:00:0{n}+00:00" for n in (1, 2, 3))


def damaged_copy(excerpt_dir: Path, tmp_path: Path, file_name: str, body_id: str) -> Path:
    target = tmp_path / "recording"
    shutil.copytree(excerpt_dir, target)
    (target / file_name).write_bytes(BODIES[body_id]())
    return target


@pytest.mark.parametrize("body_id", BODIES)
@pytest.mark.parametrize("name", STREAM_FILES)
def test_load_session_names_the_bad_file(excerpt_dir, tmp_path, name, body_id):
    target = damaged_copy(excerpt_dir, tmp_path, f"{name}.json", body_id)

    with pytest.raises(ReplayDataError, match=rf"^Invalid JSON in {name}\.json: "):
        load_session(target)


@pytest.mark.parametrize("body_id", BODIES)
@pytest.mark.parametrize(("name", "load"), [("location", load_location), ("location_all", load_location_all)])
def test_the_location_loaders_name_the_bad_file(excerpt_dir, tmp_path, name, load, body_id):
    target = damaged_copy(excerpt_dir, tmp_path, f"{name}.json", body_id)

    with pytest.raises(ReplayDataError, match=rf"^Invalid JSON in {name}\.json: "):
        load(target)


@pytest.mark.parametrize("body_id", BODIES)
def test_a_bad_manifest_gives_no_start_time_and_no_circuit_name(excerpt_dir, tmp_path, body_id):
    target = damaged_copy(excerpt_dir, tmp_path, "manifest.json", body_id)

    session = load_session(target)

    assert session.replay_start is None
    assert session.circuit_name is None


def point(date: str, driver: int) -> dict[str, Any]:
    return {"date": date, "driver_number": driver, "x": 1.0, "y": 2.0}


@pytest.mark.parametrize(("name", "load"), [("location", load_location), ("location_all", load_location_all)])
def test_location_points_are_in_date_order(tmp_path, name, load):
    rows = [point(D3, 7), point(D1, 5), point(D1, 4), point(D2, 6)]
    (tmp_path / f"{name}.json").write_text(json.dumps(rows), encoding="utf-8")

    points = load(tmp_path)

    # Equal dates keep the order of the file.
    assert [(p.date.second, p.driver_number) for p in points] == [(1, 5), (1, 4), (2, 6), (3, 7)]


async def open_live(store, replay_dir: Path, gate) -> PitwallApp:
    app = PitwallApp(config=AppConfig(season=2026, replay_dir=str(replay_dir)), store=store, replay_sleep=gate.sleep)
    return app


async def test_the_live_screen_shows_replay_unavailable_for_a_bad_file(injected_store, excerpt_dir, tmp_path):
    _conn, client, store, _requests = injected_store
    target = damaged_copy(excerpt_dir, tmp_path, "laps.json", "deep_list")
    app = await open_live(store, target, TickGate())

    async with app.run_test() as pilot:
        await app.workers.wait_for_complete()
        await pilot.press("l")
        await app.screen.workers.wait_for_complete()
        await pilot.pause()
        status = str(app.screen.query_one("#live-status", Static).content)

        assert status == LOAD_FAILED
        assert app.is_running
    await client.aclose()


async def test_the_strategy_screen_shows_load_failed_for_a_bad_file(injected_store, excerpt_dir, tmp_path):
    _conn, client, store, _requests = injected_store
    target = damaged_copy(excerpt_dir, tmp_path, "stints.json", "bad_utf8")
    app = make_app(store, SleepGate(), replay_dir=str(target))

    async with app.run_test(size=(80, 24)) as pilot:
        await goto_game(app, pilot)
        w = widgets(app.screen)
        await settle(pilot, lambda: str(w["status"].content) == GAME_LOAD_FAILED)

        assert app.is_running
    await client.aclose()


async def test_a_recording_with_location_rows_out_of_order_plays(injected_store, excerpt_dir, tmp_path):
    _conn, client, store, _requests = injected_store
    target = tmp_path / "recording"
    shutil.copytree(excerpt_dir, target)
    path = target / "location_all.json"
    path.write_text(json.dumps(list(reversed(json.loads(path.read_text(encoding="utf-8"))))), encoding="utf-8")
    gate = TickGate()
    app = await open_live(store, target, gate)

    try:
        async with app.run_test() as pilot:
            await app.workers.wait_for_complete()
            await pilot.press("l")
            for _ in range(100):
                if gate.history:
                    break
                await pilot.pause()
            status = str(app.screen.query_one("#live-status", Static).content)

            assert gate.history
            assert not status.startswith("Replay unavailable")
            assert app.is_running
    finally:
        for _ in range(10):
            gate.release()
    await client.aclose()
