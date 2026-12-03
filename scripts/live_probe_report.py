"""The Markdown report of the live probe: render a Summary for a person to read."""

from typing import Any

from live_probe_checks import EXIT_MEANINGS, Summary

TITLE_LIMIT = 120


def _text(text: object, limit: int | None = None) -> str:
    """Make free text safe for one Markdown line: no control character, tag, table break, or newline."""
    plain = "".join(char if char.isprintable() else " " for char in str(text))
    safe = plain.replace("<", "&lt;").replace(">", "&gt;").replace("|", "\\|")
    return safe if limit is None else safe[:limit]


def _pairs(counts: dict[str, int]) -> str:
    return ", ".join(f"{_text(key)}: {value}" for key, value in sorted(counts.items())) or "none"


def _build_line(build: Any) -> str:
    """One line naming the code that produced the ledger."""
    if not isinstance(build, dict):
        return "Build: unknown"
    commit = build.get("commit")
    tree = {True: "dirty tree", False: "clean tree", None: "tree state unknown"}.get(
        build.get("dirty"), "tree state unknown"
    )
    shown = commit[:12] if isinstance(commit, str) and commit else "unknown"
    return _text(f"Build: {build.get('version')}, commit {shown}, {tree}")


def render_markdown(summary: Summary, title: str) -> str:
    """Render the report a person reads after the session."""
    stats = summary.stats
    latency = stats["latency_ms"]
    timing = ", ".join(f"{name} {value:.0f} ms" for name, value in latency.items()) or "no successful request"
    lines = [
        f"# Live probe report — {_text(title, TITLE_LIMIT)}",
        "",
        f"Result: exit code {summary.exit_code} ({EXIT_MEANINGS[summary.exit_code]}).",
        "",
        f"{_build_line(stats.get('build'))}.",
        "",
        f"Ledger window: {_text(stats['first_ts'])} to {_text(stats['last_ts'])}.",
        "",
        "## Checks",
        "",
        "| Check | Verdict | Evidence |",
        "|---|---|---|",
        *(f"| {_text(c.title)} | {_text(c.verdict)} | {_text(c.evidence)} |" for c in summary.checks),
        "",
        "## Requests",
        "",
        f"- Total: {stats['requests_total']} ({stats['bytes_total']} bytes)",
        f"- By status: {_pairs(stats['requests_by_status'])}",
        f"- By path: {_pairs(stats['requests_by_path'])}",
        f"- Latency of successful requests: {timing}",
        f"- Watch outcomes: {_pairs(stats['watch_outcomes'])}",
        "",
        "## Statuses seen, in first-seen order",
        "",
        "| Status | State | First seen | Samples |",
        "|---|---|---|---|",
        *(
            f"| {_text(e['status'])} | {_text(e['state'])} | {_text(e['first_ts'])} | {e['samples']} |"
            for e in stats["statuses_seen"]
        ),
    ]
    return "\n".join(lines) + "\n"
