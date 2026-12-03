"""Behavior tests for the verdict rules of the whole ledger and the safety of the written report."""

from datetime import datetime, timedelta
from typing import Any

from live_probe_checks import FREE_LIMITS, analyze
from live_probe_report import render_markdown
from test_live_probe_checks import (
    BUILD,
    SESSION_END,
    T0,
    at,
    discovery,
    event,
    healthy_ledger,
    http,
    probe_start,
    sample,
    ticking,
    watch,
)

# --- C9: exit codes ---------------------------------------------------------


def test_analyze_exit_code_is_1_for_a_failed_check_even_when_the_app_never_ran():
    records = [watch(0, "open"), discovery(0, phase="watch", status=429)]
    assert analyze(records, FREE_LIMITS, T0, SESSION_END).exit_code == 1


def test_analyze_exit_code_is_4_when_access_failed_and_no_data_arrived_even_with_other_failures():
    records = [
        watch(0, "denied", http_status=401),
        discovery(0, phase="watch", status=401),
        discovery(1, phase="watch", status=429),
    ]
    assert analyze(records, FREE_LIMITS, T0, SESSION_END).exit_code == 4


def test_analyze_exit_code_is_1_when_access_failed_but_live_data_arrived():
    records = [*healthy_ledger(), http(300, status=401)]
    assert analyze(records, FREE_LIMITS, T0, SESSION_END).exit_code == 1


def test_analyze_exit_code_is_3_when_the_coverage_is_thin():
    records = [r for r in healthy_ledger() if not (r["kind"] == "sample" and _after(r, 900))]
    assert analyze(records, FREE_LIMITS, T0, SESSION_END).exit_code == 3


def without_probe_start(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in records if r.get("name") != "probe_start"]


def _after(record: dict[str, Any], seconds: float) -> bool:
    return datetime.fromisoformat(record["ts"]) > T0 + timedelta(seconds=seconds)


def test_analyze_exit_code_is_1_when_the_session_differs_from_the_expected_one():
    records = [probe_start(session=99999), *without_probe_start(healthy_ledger())]
    summary = analyze(records, FREE_LIMITS, T0, SESSION_END)
    assert summary.exit_code == 1
    assert next(c for c in summary.checks if c.check_id == "session").verdict == "fail"


def test_analyze_exit_code_is_3_when_a_requested_outage_drill_was_not_observed():
    records = [probe_start(outage_at=at(100), outage_for=45), *without_probe_start(healthy_ledger())]
    assert analyze(records, FREE_LIMITS, T0, SESSION_END).exit_code == 3


def test_analyze_exit_code_is_3_when_a_requested_rejoin_did_not_happen():
    records = [probe_start(rejoin_at=at(300)), *without_probe_start(healthy_ledger())]
    assert analyze(records, FREE_LIMITS, T0, SESSION_END).exit_code == 3


def test_analyze_exit_code_is_0_when_every_requested_drill_passed():
    base = [r for r in healthy_ledger() if r.get("name") not in ("probe_start", "run_end")]
    records = [
        probe_start(outage_at=at(100), outage_for=45, rejoin_at=at(1000)),
        *base,
        event(100, "outage_start"),
        event(145, "outage_end"),
        http(110, status=None, error="ConnectError", injected=True),
        ticking(120, suffix=" · retrying (1)", changed=False),
        event(1000, "run_end", reason="rejoin", run=1, return_code=None),
        event(1005, "run_start", run=2),
        ticking(1020, run=2),
        event(2410, "run_end", run=2),
    ]
    summary = analyze(records, FREE_LIMITS, T0, SESSION_END)
    assert [(c.check_id, c.evidence) for c in summary.checks if c.verdict == "fail"] == []
    assert summary.exit_code == 0


def test_analyze_exit_code_is_1_when_the_app_crashed_with_a_nonzero_return_code():
    records = [*healthy_ledger(), event(2420, "run_end", return_code=3)]
    assert analyze(records, FREE_LIMITS, T0, SESSION_END).exit_code == 1


# --- C10: report safety ------------------------------------------------------

HOSTILE_TITLE = "Race\n| x | pass |\n<img src=x>\x1b[31m"


def test_render_markdown_neutralizes_a_hostile_title():
    summary = analyze(healthy_ledger(), FREE_LIMITS, T0, SESSION_END)
    text = render_markdown(summary, HOSTILE_TITLE)
    heading = text.splitlines()[0]
    assert heading.startswith("# Live probe report — Race")
    assert "<img" not in text
    assert "&lt;img src=x&gt;" in heading
    assert "\x1b" not in text
    assert "\n| x | pass |" not in text
    assert "\\| x \\| pass \\|" in heading


def test_render_markdown_caps_the_title_at_120_characters():
    text = render_markdown(analyze(healthy_ledger(), FREE_LIMITS, T0, SESSION_END), "A" * 500)
    heading = text.splitlines()[0]
    assert heading.count("A") == 120


def test_render_markdown_neutralizes_evidence_and_statuses():
    records = [
        *healthy_ledger(),
        sample(30, "Live unavailable — latest session (Race\n| x | pass |\n<b>\x1b) ended 21:00 UTC."),
        http(31, status=500, path="/v1/a|b<c>", detail="x"),
    ]
    text = render_markdown(analyze(records, FREE_LIMITS, T0, SESSION_END), "Race")
    assert "<b>" not in text
    assert "\x1b" not in text
    assert not any(line.startswith("| x |") for line in text.splitlines())


# --- C11: the build in the report -------------------------------------------


def test_render_markdown_names_the_build():
    summary = analyze(healthy_ledger(), FREE_LIMITS, T0, SESSION_END)
    text = render_markdown(summary, "Practice 1")
    assert "Build: 0.3.0, commit 0123456789ab, clean tree" in text
    assert summary.stats["build"] == BUILD


def test_render_markdown_flags_a_dirty_tree_and_an_unknown_commit():
    dirty = {"version": "0.3.0", "commit": "abcdef0123456789", "dirty": True}
    unknown = {"version": "0.3.0", "commit": None, "dirty": None}
    dirty_text = render_markdown(analyze([probe_start(build=dirty)], FREE_LIMITS, T0, SESSION_END), "x")
    unknown_text = render_markdown(analyze([probe_start(build=unknown)], FREE_LIMITS, T0, SESSION_END), "x")
    assert "Build: 0.3.0, commit abcdef012345, dirty tree" in dirty_text
    assert "Build: 0.3.0, commit unknown, tree state unknown" in unknown_text


def test_render_markdown_says_the_build_is_unknown_for_an_old_ledger():
    text = render_markdown(analyze([watch(0, "ended")], FREE_LIMITS, None, None), "x")
    assert "Build: unknown" in text
