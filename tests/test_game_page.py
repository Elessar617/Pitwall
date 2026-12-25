"""The page of the strategy game explains the two laps of one pit stop, with an example that the demo recording gives."""

import asyncio
import re
from pathlib import Path

import pytest
from textual.widgets import Static

from pitwall.app import PitwallApp
from pitwall.config import AppConfig
from pitwall.game.model import Decision, StrategyPlan
from pitwall.game.score import (
    CLASSIFICATION_CLOSE_POINTS,
    CLASSIFICATION_EXACT_POINTS,
    COMPOUND_MATCH_POINTS,
    DECISION_MATCH_POINTS,
    DECISION_MISS_PENALTY,
    GAME_START,
    PIT_CLOSE_POINTS,
    PIT_EXACT_POINTS,
    PIT_TOLERANCE_LAPS,
    STINT_COUNT_PENALTY,
    actual_outcome,
    advance,
    score_plan,
)
from pitwall.openf1.replay import load_session, merge_events

PAGE = Path(__file__).resolve().parents[1] / "www" / "features" / "game.md"
# The plan of the example: the text of the page, the lap of its second stop, and the keys that commit it.
PLAN = "driver NOR, tyres INTERMEDIATE, MEDIUM, MEDIUM, pit laps 1 and 15, finish P14"
SECOND_STOP = 15
KEYS = ("enter", "4", "2", "2", "enter", "1", "enter", "1", "5", "enter", "1", "4", "enter")


@pytest.fixture
def section():
    return PAGE.read_text(encoding="utf-8").partition("\n### One stop, two laps\n")[2].partition("\n#")[0]


@pytest.fixture
def demo(excerpt_dir):
    return load_session(excerpt_dir)


async def _play_the_demo(store, excerpt_dir) -> dict[str, str]:
    """Commit the plan of the example, and return the texts of the screen after the last event of the demo."""

    async def no_wait(_seconds):
        await asyncio.sleep(0)

    config = AppConfig(season=2026, replay_dir=str(excerpt_dir), replay_speed=60.0)
    app = PitwallApp(config=config, store=store, replay_sleep=no_wait)
    async with app.run_test(size=(80, 24)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.press("g")
        await app.workers.wait_for_complete()
        await pilot.press(*KEYS)
        await app.workers.wait_for_complete()
        await pilot.pause()
        return {widget.id: str(widget.content) for widget in app.screen.query(Static) if widget.id}


async def test_the_example_shows_the_two_lines_that_the_demo_gives(injected_store, excerpt_dir, section):
    _conn, client, store, _requests = injected_store

    shown = await _play_the_demo(store, excerpt_dir)

    await client.aclose()
    (pit_line,) = [line for line in shown["game-score"].splitlines() if line.startswith("Pit laps:")]
    text = " ".join(section.split())
    assert shown["game-plan"] == "Plan — NOR · INTERMEDIATE → MEDIUM → MEDIUM · pit 1, 15 · P14"
    assert (
        f'To see both laps, start `pitwall --demo`, press <span class="pitwall-key">g</span>, and commit this plan: {PLAN}.'
    ) in text
    assert re.findall(r"^```\n(.*?)\n```$", section, re.DOTALL | re.MULTILINE) == [shown["game-event"], pit_line]
    # The sentences around the two lines hold the same laps and points as the app.
    event_lap = int(shown["game-event"].partition(" — lap ")[2].partition(" ")[0])
    score_lap = int(pit_line.rpartition(", ")[2].rstrip(")"))
    assert SECOND_STOP - score_lap == 1
    assert f"The event line gives lap {event_lap} to the second stop:" in text
    assert (
        f"The score gives lap {score_lap} to the same stop. So your plan is one lap off there, "
        f"and this stop gets +{PIT_CLOSE_POINTS} and not +{PIT_EXACT_POINTS}:"
    ) in text


def test_the_example_says_which_stop_gets_a_prompt_in_the_demo(demo, section):
    (number,) = [driver.driver_number for driver in demo.drivers if driver.name_acronym == "NOR"]
    plan = StrategyPlan(number, ("INTERMEDIATE", "MEDIUM", "MEDIUM"), (1, SECOND_STOP), 14)

    _state, prompts = advance(GAME_START, tuple(merge_events(demo)), plan)

    first_lap = min(lap.lap_number for lap in demo.laps if lap.driver_number == number)
    ((prompt_lap, stop),) = [(prompt.lap, prompt.planned_lap) for prompt in prompts if prompt.kind == "window"]
    assert stop == SECOND_STOP
    assert (
        f"The demo has no lap of NOR before lap {first_lap}. "
        f"So only the second stop gets a prompt, and this prompt comes on lap {prompt_lap}."
    ) in " ".join(section.split())


def test_the_decisions_use_the_lap_of_the_pit_event_and_the_pit_laps_use_the_stint(demo, section):
    # Lap 16 is one lap from the pit event on lap 15, and two laps from the end of the stint on lap 14.
    (number,) = [driver.driver_number for driver in demo.drivers if driver.name_acronym == "NOR"]
    plan = StrategyPlan(number, ("INTERMEDIATE", "MEDIUM", "MEDIUM"), (1, 16), 14)

    state, prompts = advance(GAME_START, tuple(merge_events(demo)), plan)
    actual = actual_outcome(demo.stints, state, number)
    score = score_plan(plan, actual, (Decision(16, "pit"),), len(prompts))

    assert (actual.pit_event_laps, actual.pit_laps) == ((15,), (1, 14))
    assert (score.decisions, score.pit_laps) == (DECISION_MATCH_POINTS, PIT_EXACT_POINTS)
    text = " ".join(section.split())
    assert "One pit stop can show two different laps, because OpenF1 records stops in two lists:" in text
    assert "The event line shows this lap, and **Decisions** uses it." in text
    assert "It ends with the last lap on the old tyres. **Pit laps** uses this lap." in text


def test_the_table_of_the_page_holds_the_points_of_the_code():
    table = PAGE.read_text(encoding="utf-8").partition("| --- | --- |\n")[2].partition("\n\n")[0]

    assert table.splitlines() == [
        f"| Tyres | +{COMPOUND_MATCH_POINTS} per matching compound, \u2212{STINT_COUNT_PENALTY} per stint-count miss |",
        f"| Pit laps | +{PIT_EXACT_POINTS} exact, +{PIT_CLOSE_POINTS} one lap off |",
        f"| Decisions | +{DECISION_MATCH_POINTS} when your call matched reality, \u2212{DECISION_MISS_PENALTY} when it didn't |",
        f"| Finish | +{CLASSIFICATION_EXACT_POINTS} exact, +{CLASSIFICATION_CLOSE_POINTS} within two places |",
    ]


def test_the_page_names_the_limit_of_one_lap_for_the_event_line_and_for_the_decisions(section):
    page = " ".join(PAGE.read_text(encoding="utf-8").split())

    assert PIT_TOLERANCE_LAPS == 1
    assert "the event line shows the lap of the stop, and your planned lap if it is at most one lap away." in page
    assert "A pit event at most one lap from your planned lap counts as the planned stop." in " ".join(section.split())


def test_a_pit_event_of_the_demo_has_the_lap_after_the_last_lap_of_the_stint(demo, section):
    names = {driver.driver_number: driver.name_acronym for driver in demo.drivers}
    stint_ends = {(stint.driver_number, stint.lap_end) for stint in demo.stints}

    assert [names[stop.driver_number] for stop in demo.pit] == ["NOR", "PER"]
    assert all((stop.driver_number, stop.lap_number - 1) in stint_ends for stop in demo.pit)
    text = " ".join(section.split())
    assert "The two laps can differ by one, and this depends on the recording." in text
    assert "In the demo, the pit event has the lap after the last lap of the stint." in text
    assert "only NOR and PER have a pit event in it" in text


def test_a_call_for_another_driver_of_the_demo_does_not_match_although_the_score_shows_the_stop(demo, section):
    (number,) = [driver.driver_number for driver in demo.drivers if driver.name_acronym == "OCO"]
    plan = StrategyPlan(number, ("INTERMEDIATE", "MEDIUM"), (15,), 5)

    state, prompts = advance(GAME_START, tuple(merge_events(demo)), plan)
    actual = actual_outcome(demo.stints, state, number)
    score = score_plan(plan, actual, (Decision(15, "pit"),), len(prompts))

    assert 15 in actual.pit_laps
    assert (score.pit_laps, score.decisions) == (10, -5)
    text = " ".join(section.split())
    assert "For another driver, the call `[1] pit now` does not match, also when **Pit laps** shows the stop." in text
