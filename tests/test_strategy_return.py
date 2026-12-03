"""The Strategy screen starts again after the user leaves it and comes back."""

# ruff: noqa: RUF001 - pinned status literals contain the multiplication sign

import asyncio
import threading

from textual.widgets import Static

from pitwall.app import PitwallApp
from pitwall.config import AppConfig
from pitwall.openf1.replay import load_session as real_load_session
from pitwall.screens import StrategyScreen

NO_REPLAY = "Strategy game requires a replay — start pitwall with --replay <fixtures-dir>."
COMMIT_PROMPT = "Strategy — commit a plan to start the race."
LOAD_FAILED = "Strategy game unavailable — failed to load replay data."
FIRST_DRAFT = "Driver: 1 NOR · Up/Down select · Enter confirm"
WIZARD_PRESSES = ["enter", "2", "2", "enter", "1", "6", "enter", "1", "4"]
GAME_OVER_PREFIX = "Game over · NOR · final score "
# Bounds of the waits. One pause lets the event loop run once.
MAX_PAUSES = 100
MAX_DRAIN_PAUSES = 400


class SleepGate:
    def __init__(self):
        self.queue = asyncio.Queue()
        self.history = []

    async def sleep(self, seconds: float):
        self.history.append(seconds)
        await self.queue.get()
        self.queue.task_done()

    def release(self):
        self.queue.put_nowait(True)


def widgets(screen):
    return {
        name: screen.query_one(f"#game-{name}", Static)
        for name in ("status", "form", "plan", "prompt", "event", "score")
    }


def text(widget):
    return str(widget.content)


async def settle(pilot, predicate, tries=MAX_PAUSES):
    for _ in range(tries):
        if predicate():
            return
        await pilot.pause()
    raise AssertionError("condition never settled")  # noqa: TRY003 - test helper


def make_app(store, gate, replay_dir=None):
    config = AppConfig(season=2026, replay_dir=replay_dir, replay_speed=60.0)
    return PitwallApp(config=config, store=store, replay_sleep=gate.sleep)


async def press(pilot, key):
    await pilot.press(key)
    await pilot.pause()


async def goto_game(app, pilot):
    await app.workers.wait_for_complete()
    await press(pilot, "g")


async def leave_and_return(pilot):
    await press(pilot, "s")
    await press(pilot, "g")


async def fill_wizard(pilot):
    for key in WIZARD_PRESSES:
        await press(pilot, key)


async def setup_to_predicted(app, pilot):
    await goto_game(app, pilot)
    w = widgets(app.screen)
    await settle(pilot, lambda: text(w["status"]) == COMMIT_PROMPT)
    await fill_wizard(pilot)
    return w


async def start_the_run(app, pilot, gate):
    """Commit the plan and wait until the engine shows its first status."""
    w = await setup_to_predicted(app, pilot)
    await press(pilot, "enter")
    await settle(pilot, lambda: len(gate.history) == 1)
    gate.release()
    await settle(pilot, lambda: text(w["status"]) == "Game ×60 · NOR · 20:30:00 UTC")
    return w


async def finish_the_run(pilot, gate, w):
    for _ in range(MAX_DRAIN_PAUSES):
        if text(w["status"]).startswith(GAME_OVER_PREFIX):
            return
        gate.release()
        await pilot.pause()
    raise AssertionError("the run never ended")  # noqa: TRY003 - test helper


def count_load_session(monkeypatch, first_call=None):
    """Replace load_session with a counting wrapper. The first call blocks on first_call when it is given."""
    calls = []

    def wrapper(path):
        calls.append(path)
        if first_call is not None and len(calls) == 1:
            first_call.wait()
        return real_load_session(path)

    monkeypatch.setattr("pitwall.screens.strategy.load_session", wrapper)
    return calls


async def test_return_during_a_run_shows_the_plan_form_again(injected_store, excerpt_dir):
    _conn, client, store, _requests = injected_store
    gate = SleepGate()
    app = make_app(store, gate, replay_dir=str(excerpt_dir))
    async with app.run_test(size=(80, 24)) as pilot:
        await start_the_run(app, pilot, gate)

        await leave_and_return(pilot)

        w = widgets(app.screen)
        assert w["form"].display is True
        assert text(w["form"]) == FIRST_DRAFT
        for name in ("plan", "prompt", "event", "score"):
            assert w[name].display is False
        assert text(w["status"]) == COMMIT_PROMPT
    await client.aclose()


async def test_a_new_game_can_start_after_a_return_during_a_run(injected_store, excerpt_dir):
    _conn, client, store, _requests = injected_store
    gate = SleepGate()
    app = make_app(store, gate, replay_dir=str(excerpt_dir))
    async with app.run_test(size=(80, 24)) as pilot:
        await start_the_run(app, pilot, gate)
        await leave_and_return(pilot)
        w = widgets(app.screen)

        await fill_wizard(pilot)
        await press(pilot, "enter")
        await finish_the_run(pilot, gate, w)

        assert text(w["status"]).startswith(GAME_OVER_PREFIX)
        assert w["score"].display is True
    await client.aclose()


async def test_return_during_the_set_up_starts_the_load_again(injected_store, excerpt_dir, monkeypatch):
    _conn, client, store, _requests = injected_store
    release = threading.Event()
    calls = count_load_session(monkeypatch, first_call=release)
    gate = SleepGate()
    app = make_app(store, gate, replay_dir=str(excerpt_dir))
    async with app.run_test(size=(80, 24)) as pilot:
        try:
            await goto_game(app, pilot)
            await leave_and_return(pilot)
            w = widgets(app.screen)
            await settle(pilot, lambda: w["form"].display is True)
        finally:
            release.set()

        assert text(w["status"]) == COMMIT_PROMPT
        assert len(calls) == 2
    await client.aclose()


async def test_return_after_a_game_that_ended_keeps_the_score(injected_store, excerpt_dir):
    _conn, client, store, _requests = injected_store
    gate = SleepGate()
    app = make_app(store, gate, replay_dir=str(excerpt_dir))
    async with app.run_test(size=(80, 24)) as pilot:
        w = await start_the_run(app, pilot, gate)
        await finish_the_run(pilot, gate, w)
        score_before = text(w["score"])
        status_before = text(w["status"])

        await leave_and_return(pilot)
        for key in ("1", "2", "enter"):
            await press(pilot, key)

        w = widgets(app.screen)
        assert text(w["score"]) == score_before
        assert w["score"].display is True
        assert text(w["status"]) == status_before
        assert status_before.startswith(GAME_OVER_PREFIX)
    await client.aclose()


async def test_return_before_a_commit_keeps_the_draft(injected_store, excerpt_dir):
    _conn, client, store, _requests = injected_store
    gate = SleepGate()
    app = make_app(store, gate, replay_dir=str(excerpt_dir))
    async with app.run_test(size=(80, 24)) as pilot:
        w = await setup_to_predicted(app, pilot)
        draft_before = text(w["form"])

        await leave_and_return(pilot)

        w = widgets(app.screen)
        assert text(w["form"]) == draft_before
        assert draft_before.startswith("Predicted finish: P14")
        assert w["form"].display is True
    await client.aclose()


async def test_the_first_show_loads_once(injected_store, excerpt_dir, monkeypatch):
    _conn, client, store, _requests = injected_store
    calls = count_load_session(monkeypatch)
    gate = SleepGate()
    app = make_app(store, gate, replay_dir=str(excerpt_dir))
    async with app.run_test(size=(80, 24)) as pilot:
        await goto_game(app, pilot)
        w = widgets(app.screen)
        await settle(pilot, lambda: text(w["status"]) == COMMIT_PROMPT)
        await pilot.pause()

        assert len(calls) == 1
        assert isinstance(app.screen, StrategyScreen)
    await client.aclose()


async def test_return_after_a_failed_load_does_not_start_the_load_again(injected_store, tmp_path, monkeypatch):
    _conn, client, store, _requests = injected_store
    empty = tmp_path / "empty"
    empty.mkdir()
    calls = count_load_session(monkeypatch)
    app = make_app(store, SleepGate(), replay_dir=str(empty))
    async with app.run_test(size=(80, 24)) as pilot:
        await goto_game(app, pilot)
        w = widgets(app.screen)
        await settle(pilot, lambda: text(w["status"]) == LOAD_FAILED)

        await leave_and_return(pilot)
        await app.workers.wait_for_complete()

        assert text(widgets(app.screen)["status"]) == LOAD_FAILED
        assert len(calls) == 1
    await client.aclose()


async def test_without_replay_or_demo_the_text_is_unchanged(injected_store):
    _conn, client, store, _requests = injected_store
    gate = SleepGate()
    app = make_app(store, gate)
    async with app.run_test(size=(80, 24)) as pilot:
        await goto_game(app, pilot)
        assert text(widgets(app.screen)["status"]) == NO_REPLAY

        await leave_and_return(pilot)

        w = widgets(app.screen)
        assert text(w["status"]) == NO_REPLAY
        assert w["form"].display is False
    await client.aclose()


def prompt_is_shown(w):
    return w["prompt"].display is True


async def drain_until(pilot, gate, predicate):
    """Release the sleep gate until the predicate holds. Return False when the bound runs out first."""
    for _ in range(MAX_DRAIN_PAUSES):
        if predicate():
            return True
        gate.release()
        await pilot.pause()
    return predicate()


async def abandon_a_run_at_its_window_prompt(app, pilot, gate, decision_key=None):
    """Start a run, wait for the pit window prompt, then leave and come back. Return the new widgets."""
    w = await start_the_run(app, pilot, gate)
    assert await drain_until(pilot, gate, lambda: prompt_is_shown(w))
    if decision_key is not None:
        await press(pilot, decision_key)
    await leave_and_return(pilot)
    return widgets(app.screen)


async def play_the_second_game_to_its_prompt(app, pilot, gate, w):
    await fill_wizard(pilot)
    await press(pilot, "enter")
    return await drain_until(pilot, gate, lambda: prompt_is_shown(w))


async def play_a_fresh_game_without_a_decision(store, excerpt_dir):
    """Return the score text and the status text of one whole game in a new app."""
    gate = SleepGate()
    app = make_app(store, gate, replay_dir=str(excerpt_dir))
    async with app.run_test(size=(80, 24)) as pilot:
        w = await start_the_run(app, pilot, gate)
        await finish_the_run(pilot, gate, w)
        return text(w["score"]), text(w["status"])


async def test_the_second_game_shows_its_pit_window_prompt_again(injected_store, excerpt_dir):
    _conn, client, store, _requests = injected_store
    gate = SleepGate()
    app = make_app(store, gate, replay_dir=str(excerpt_dir))
    async with app.run_test(size=(80, 24)) as pilot:
        w = await abandon_a_run_at_its_window_prompt(app, pilot, gate)
        assert w["prompt"].display is False

        shown = await play_the_second_game_to_its_prompt(app, pilot, gate, w)

        assert shown
        assert text(w["prompt"]).startswith("Pit window — planned stop at lap")
    await client.aclose()


async def test_the_second_game_asks_for_one_decision_at_the_window(injected_store, excerpt_dir):
    _conn, client, store, _requests = injected_store
    gate = SleepGate()
    app = make_app(store, gate, replay_dir=str(excerpt_dir))
    async with app.run_test(size=(80, 24)) as pilot:
        w = await abandon_a_run_at_its_window_prompt(app, pilot, gate)
        assert await play_the_second_game_to_its_prompt(app, pilot, gate, w)

        await press(pilot, "1")

        assert text(w["prompt"]).startswith("Decision recorded — pit now")
    await client.aclose()


async def test_the_second_game_ends_with_the_score_and_status_of_a_fresh_game(injected_store, excerpt_dir):
    _conn, client, store, _requests = injected_store
    fresh_score, fresh_status = await play_a_fresh_game_without_a_decision(store, excerpt_dir)
    gate = SleepGate()
    app = make_app(store, gate, replay_dir=str(excerpt_dir))
    async with app.run_test(size=(80, 24)) as pilot:
        w = await abandon_a_run_at_its_window_prompt(app, pilot, gate, decision_key="1")
        assert await play_the_second_game_to_its_prompt(app, pilot, gate, w)

        await finish_the_run(pilot, gate, w)

        assert text(w["score"]) == fresh_score
        assert text(w["status"]) == fresh_status
    await client.aclose()
