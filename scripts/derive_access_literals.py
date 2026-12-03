#!/usr/bin/env python3

"""Derive the access literals of iteration 17 from the real code and the real documents.

Run from the repo root:  uv run python scripts/derive_access_literals.py

Every comparison prints the EXPECTED value (typed here from the SPEC tables) and the DERIVED
value (computed from the code or read from a document) on separate lines. The last line is
`MATCH VERDICT: SUCCESS` only when every comparison matched.
"""

import ast
import asyncio
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from live_probe_checks import classify_status

from pitwall.openf1 import (
    OpenF1AccessDeniedError,
    OpenF1Client,
    OpenF1Credentials,
    OpenF1Error,
    OpenF1LoginError,
)
from pitwall.openf1.auth import CredentialsError, credentials_from_env
from pitwall.openf1.client import DEFAULT_TOKEN_LIFETIME_S, MAX_TOKEN_LIFETIME_S, _parse_token_answer, _token_lifetime
from pitwall.openf1.live import LiveSource
from pitwall.openf1.models import Session
from pitwall.openf1.pacer import RequestPacer
from pitwall.screens import live_status

REPO_ROOT = Path(__file__).resolve().parent.parent
CHECKLIST = REPO_ROOT / "ship" / "live-validation-checklist.md"
MAX_FUNCTION_LINES = 60
MAX_FILE_LINES = 800
ALLOWED_LONG_FUNCTIONS = {"parse_args", "_replay_worker"}
CHANGED_FILES = (
    "src/pitwall/openf1/__init__.py",
    "src/pitwall/openf1/auth.py",
    "src/pitwall/openf1/client.py",
    "src/pitwall/openf1/errors.py",
    "src/pitwall/openf1/live.py",
    "src/pitwall/openf1/models.py",
    "src/pitwall/openf1/pacer.py",
    "src/pitwall/screens/live_status.py",
    "src/pitwall/screens/live_timing.py",
    "src/pitwall/app.py",
    "src/pitwall/cli.py",
    "scripts/live_probe.py",
    "scripts/live_probe_checks.py",
    "scripts/derive_access_literals.py",
)

# EXPECTED strings: typed from the "Pinned strings" table of the SPEC. {N} is the HTTP status.
EXPECTED_STATUS = {
    "S-REFUSED-ANON": (
        "Live unavailable — OpenF1 refused access (HTTP 401). "
        "Live data needs an OpenF1 subscription: set OPENF1_USERNAME and OPENF1_PASSWORD.",
        "refused",
    ),
    "S-REFUSED-AUTH": (
        "Live unavailable — OpenF1 refused access (HTTP 403). Check that the account has an OpenF1 subscription.",
        "refused",
    ),
    "S-LOGIN": (
        "Live unavailable — OpenF1 login failed (HTTP 401). Check OPENF1_USERNAME and OPENF1_PASSWORD.",
        "login_failed",
    ),
    "S-LOGIN-OTHER": ("Live unavailable — OpenF1 login failed (HTTP 500).", "login_failed"),
    "S-STOP-REFUSED": ("Live stopped — OpenF1 refused access (HTTP 403).", "stopped_refused"),
    "S-STOP-LOGIN": ("Live stopped — OpenF1 login failed (HTTP 401).", "stopped_refused"),
}
EXPECTED_NOTIFICATION = {"N-REFUSED": "OpenF1 refused access (HTTP 401)", "N-LOGIN": "OpenF1 login failed (HTTP 401)"}
EXPECTED_USAGE = {
    "E-HALF-P": "OPENF1_PASSWORD is not set, but OPENF1_USERNAME is set. Set both or neither.",
    "E-HALF-U": "OPENF1_USERNAME is not set, but OPENF1_PASSWORD is set. Set both or neither.",
}
EXPECTED_OLD_STATUS = {
    "Connecting to live session…": "connecting",
    "No live session — start pitwall with --live or --replay <fixtures-dir>.": "not_live",
    "Live: Race — waiting for data…": "waiting",
    "Live · data to 20:32:29 UTC": "ticking",
    "Live · data to 20:32:29 UTC · retrying (1)": "ticking",
    "Live ended · data to 20:32:29 UTC": "ended",
    "Live unavailable — could not reach OpenF1.": "unreachable",
    "Live unavailable — no session found.": "no_session",
    "Live: Race has not started — begins 19:00 UTC.": "upcoming",
    "Live unavailable — latest session (Race) ended 21:00 UTC.": "session_ended",
}
# EXPECTED budget numbers: typed from the "Request budget" section of the SPEC.
EXPECTED_BUDGET = {
    "requests in the first 60 s": 22,
    "worst closed 60 s window in the first 120 s": 26,
    "worst closed 1 s window": 3,
    "token requests in 70 minutes": 2,
    "requests of tick 0": 8,
    "requests of tick 1": 6,
    "requests of tick 6 (stints)": 7,
    "worst closed 60 s window in 70 minutes is at most 30": True,
    "contrast: P=10 s without the pacer breaks the 3 per second limit": True,
    "contrast: P=10 s without the pacer breaks the 30 per minute limit": True,
}

results: list[bool] = []


def compare(label: str, expected: object, derived: object) -> None:
    ok = expected == derived
    results.append(ok)
    print(f"  {'MATCH   ' if ok else 'MISMATCH'} {label}")
    print(f"    expected: {expected!r}")
    print(f"    derived : {derived!r}")


def derive_strings() -> None:
    print("1. status, notification and usage strings (expected vs built by the code)")
    built = {
        "S-REFUSED-ANON": live_status.discovery_status(OpenF1AccessDeniedError(401), has_credentials=False),
        "S-REFUSED-AUTH": live_status.discovery_status(OpenF1AccessDeniedError(403), has_credentials=True),
        "S-LOGIN": live_status.discovery_status(OpenF1LoginError(401), has_credentials=True),
        "S-LOGIN-OTHER": live_status.discovery_status(OpenF1LoginError(500), has_credentials=True),
        "S-STOP-REFUSED": live_status.stopped_status(OpenF1AccessDeniedError(403)),
        "S-STOP-LOGIN": live_status.stopped_status(OpenF1LoginError(401)),
    }
    for name, (text, _state) in EXPECTED_STATUS.items():
        compare(name, text, built[name])
    compare("N-REFUSED", EXPECTED_NOTIFICATION["N-REFUSED"], str(OpenF1AccessDeniedError(401)))
    compare("N-LOGIN", EXPECTED_NOTIFICATION["N-LOGIN"], str(OpenF1LoginError(401)))
    for name, env in (("E-HALF-P", {"OPENF1_USERNAME": "u"}), ("E-HALF-U", {"OPENF1_PASSWORD": "p"})):
        compare(name, EXPECTED_USAGE[name], _usage_error(env))


def _usage_error(environ: dict[str, str]) -> str:
    try:
        credentials_from_env(environ)
    except CredentialsError as exc:
        return str(exc)
    return "no error"


def checklist_strings() -> list[str]:
    """The first backticked cell of each table row of the checklist."""
    found = []
    for line in CHECKLIST.read_text(encoding="utf-8").splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if line.startswith("| ") and len(cells) >= 3 and cells[1].startswith("`") and cells[1].endswith("`"):
            found.append(cells[1].strip("`"))
    return found


def derive_checklist() -> None:
    print("2. new status strings against the checklist table and classify_status")
    table = checklist_strings()
    for name, (text, state) in EXPECTED_STATUS.items():
        compare(f"{name} is a row of the checklist table", True, text in table)
        compare(f"{name} state", state, classify_status(text))
    print("3. the ten old status strings (no regression)")
    for text, state in EXPECTED_OLD_STATUS.items():
        compare(f"row present: {text}", True, text in table)
        compare(f"state of: {text}", state, classify_status(text))


class _Clock:
    """A fake clock. Its sleep moves it, so no run waits on real time."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


class _NoPacing(RequestPacer):
    """The contrast: a pacer that never makes a request wait."""

    def next_start(self, now: float) -> float:
        return now


T0 = datetime(2026, 5, 24, 19, 0, tzinfo=UTC)
SESSION = Session(11291, 1285, "Race", T0, T0 + timedelta(hours=2))
SESSION_ROW = {
    "session_key": 11291,
    "meeting_key": 1285,
    "session_name": "Race",
    "date_start": "2026-05-24T19:00:00+00:00",
    "date_end": "2026-05-24T21:00:00+00:00",
}
DRIVER_ROW = {"driver_number": 1, "name_acronym": "VER", "full_name": "Max Verstappen", "team_name": "Red Bull"}
SIM_CREDENTIALS = OpenF1Credentials(username="sim", password="pw-SECRET-1")  # noqa: S106 - made-up simulation value


def window_maximum(times: list[float], width: float) -> int:
    ordered = sorted(times)
    return max((sum(1 for t in ordered[i:] if t <= start + width) for i, start in enumerate(ordered)), default=0)


async def simulate(poll_s: float, horizon_s: float, *, paced: bool) -> tuple[list[float], int, list[int]]:
    """Run the real client and LiveSource over a fake server. Return start times, token POSTs, per-tick counts."""
    clock = _Clock()
    starts: list[float] = []
    posts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal posts
        starts.append(clock.now)
        if request.method == "POST":
            posts += 1
            return httpx.Response(200, json={"access_token": "tok-SECRET-2", "expires_in": "3600"})
        name = request.url.path.rstrip("/").rsplit("/", 1)[-1]
        rows = {"sessions": [SESSION_ROW], "drivers": [DRIVER_ROW]}.get(name, [])
        return httpx.Response(200, json=rows)

    pacer = RequestPacer(clock=clock) if paced else _NoPacing(clock=clock)
    client = OpenF1Client(
        transport=httpx.MockTransport(handler), sleep=clock.sleep, credentials=SIM_CREDENTIALS, pacer=pacer
    )
    source = LiveSource(
        client,
        SESSION,
        poll_interval_s=poll_s,
        sleep=clock.sleep,
        clock=lambda: T0 + timedelta(minutes=10, seconds=clock.now),
    )
    per_tick: list[int] = []
    async with client:
        await client.get_sessions("latest")
        before = len(starts)
        async for _tick in source.ticks():
            per_tick.append(len(starts) - before)
            before = len(starts)
            if clock.now >= horizon_s:
                break
    return starts, posts, per_tick


def derive_budget() -> None:
    print("4. request budget, simulated with the real client, pacer and LiveSource")
    starts, posts, per_tick = asyncio.run(simulate(15.0, 70 * 60.0, paced=True))
    first_120 = [t for t in starts if t <= 120.0]
    derived = {
        "requests in the first 60 s": len([t for t in starts if t <= 60.0]),
        "worst closed 60 s window in the first 120 s": window_maximum(first_120, 60.0),
        "worst closed 1 s window": window_maximum(starts, 1.0),
        "token requests in 70 minutes": posts,
        "requests of tick 0": per_tick[0],
        "requests of tick 1": per_tick[1],
        "requests of tick 6 (stints)": per_tick[6],
        "worst closed 60 s window in 70 minutes is at most 30": window_maximum(starts, 60.0) <= 30,
    }
    contrast, _posts, _ticks = asyncio.run(simulate(10.0, 10 * 60.0, paced=False))
    derived["contrast: P=10 s without the pacer breaks the 3 per second limit"] = window_maximum(contrast, 1.0) > 3
    derived["contrast: P=10 s without the pacer breaks the 30 per minute limit"] = window_maximum(contrast, 60.0) > 30
    print(f"  P=15 s with the pacer: 70 min, {len(starts)} requests, per-tick counts {per_tick[:7]}")
    print(
        f"  P=10 s no pacer: 10 min, 1 s max {window_maximum(contrast, 1.0)}, 60 s max {window_maximum(contrast, 60.0)}"
    )
    for label, expected in EXPECTED_BUDGET.items():
        compare(label, expected, derived[label])


def long_functions(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and node.end_lineno is not None
        and node.end_lineno - node.lineno + 1 > MAX_FUNCTION_LINES
    ]


def derive_sizes() -> None:
    print("5. size caps of the changed files")
    long_found: list[str] = []
    for relative in CHANGED_FILES:
        path = REPO_ROOT / relative
        long_found += long_functions(path)
        lines = len(path.read_text(encoding="utf-8").splitlines())
        compare(f"{relative} is at most {MAX_FILE_LINES} lines", True, lines <= MAX_FILE_LINES)
    compare(
        f"functions over {MAX_FUNCTION_LINES} lines in the changed files",
        sorted(ALLOWED_LONG_FUNCTIONS),
        sorted(long_found),
    )


# EXPECTED lifetimes: typed from the AC-32 table of the SPEC (raw value, expected seconds).
EXPECTED_LIFETIMES: list[tuple[object, int]] = [
    (3600, 3600), ("3600", 3600), (" 3600 ", 3600), (1, 1), (86400, 86400), ("86400", 86400),
    (86401, 3600), ("86401", 3600), (0, 3600), (-1, 3600), ("0", 3600), ("-5", 3600), ("1e3", 3600),
    ("abc", 3600), ("", 3600), ("1234567", 3600), ("\uff19\uff19", 3600), (3600.5, 3600),
    (float("inf"), 3600), (float("nan"), 3600), (True, 3600), (None, 3600), ([1], 3600), ({"a": 1}, 3600),
    ("9" * 5000, 3600), (10**399, 3600),
]  # fmt: skip


def _lifetime_or_error(raw: object) -> object:
    try:
        return _token_lifetime(raw)
    except Exception as exc:  # a raise is a mismatch to report, not a crash of the script
        return f"raised {type(exc).__name__}"


def derive_lifetimes() -> None:
    print("7a. token lifetime range (expected vs the lifetime the client computes)")
    compare("MAX_TOKEN_LIFETIME_S", 86400, MAX_TOKEN_LIFETIME_S)
    compare("DEFAULT_TOKEN_LIFETIME_S", 3600, DEFAULT_TOKEN_LIFETIME_S)
    for raw, expected in EXPECTED_LIFETIMES:
        label = repr(raw) if len(repr(raw)) < 40 else f"{repr(raw)[:30]}... ({len(repr(raw))} chars)"
        compare(f"expires_in {label}", expected, _lifetime_or_error(raw))


# EXPECTED token verdicts: typed from the AC-33 list of the SPEC (access_token value, usable).
EXPECTED_TOKENS: list[tuple[object, bool]] = [
    ("", False), ("tok-SECRET-2\nx", False), ("tok-SECRET-2\r\n", False), ("tok SECRET", False),
    ("tok-SECRET-2\x00", False), ("tok-SECRET-2\x7f", False), ("t\u00f6k-SECRET-2", False),
    ("tok-SECRET-2\t", False), (7, False), (None, False),
    ("tok-SECRET-2", True), ("!", True), ("~", True), ("a.b-c_d~+/=", True),
]  # fmt: skip


def derive_tokens() -> None:
    print("7b. usable access_token (expected vs the verdict of the real parser)")
    for token, usable in EXPECTED_TOKENS:
        parsed = _parse_token_answer(httpx.Response(200, json={"access_token": token}))
        compare(f"access_token {token!r}", usable, parsed is not None)
    compare("access_token missing", False, _parse_token_answer(httpx.Response(200, json={})) is not None)


EXPECTED_UNEXPECTED = "OpenF1 request failed unexpectedly (RuntimeError)"  # X-UNEXPECTED with RuntimeError


def _raise_runtime_error(request: httpx.Request) -> httpx.Response:
    raise RuntimeError  # the guard never shows a message


async def _guard_text() -> str:
    async with OpenF1Client(transport=httpx.MockTransport(_raise_runtime_error), sleep=_instant) as client:
        try:
            await client.get_sessions("latest")
        except OpenF1Error as exc:
            return str(exc)
    return "no error"


async def _instant(seconds: float) -> None:
    return None


def derive_unexpected() -> None:
    print("7c. X-UNEXPECTED (expected vs the text of the client guard)")
    compare("X-UNEXPECTED", EXPECTED_UNEXPECTED, asyncio.run(_guard_text()))


def derive_credentials_repr() -> None:
    print("7d. the repr of the credentials hides both values")
    shown = repr(OpenF1Credentials(username="user-SECRET-0", password="pw-SECRET-1"))  # noqa: S106 - made-up value
    compare("repr(OpenF1Credentials(...))", "OpenF1Credentials()", shown)


EXPECTED_ENCODING = {
    "E-ENC-U": "OPENF1_USERNAME is not valid UTF-8 text. Set it to plain text and start again.",
    "E-ENC-P": "OPENF1_PASSWORD is not valid UTF-8 text. Set it to plain text and start again.",
}


def derive_encoding() -> None:
    print("7e. usage strings for a login value that is not UTF-8 (expected vs built by credentials_from_env)")
    compare(
        "E-ENC-U", EXPECTED_ENCODING["E-ENC-U"], _usage_error({"OPENF1_USERNAME": "\udcff", "OPENF1_PASSWORD": "p"})
    )
    compare(
        "E-ENC-P", EXPECTED_ENCODING["E-ENC-P"], _usage_error({"OPENF1_USERNAME": "u", "OPENF1_PASSWORD": "\udcff"})
    )


def derive_login_pattern() -> None:
    print("7f. login_failed pattern (pinned text with the names typed here vs classify_status)")
    hint = " Check OPENF1_USERNAME and OPENF1_PASSWORD."
    for label, text, state in (
        ("with the hint", f"Live unavailable \u2014 OpenF1 login failed (HTTP 401).{hint}", "login_failed"),
        ("without the hint", "Live unavailable \u2014 OpenF1 login failed (HTTP 500).", "login_failed"),
        ("with half the hint", "Live unavailable \u2014 OpenF1 login failed (HTTP 401). Check OPENF1_USERNAME.", None),
    ):
        compare(f"login_failed {label}", state, classify_status(text))


NOTES_2 = REPO_ROOT / "build" / "workflows" / "17-live-access-and-limits" / "02-implement" / "notes-2.md"
UTF8_DOCS = (
    ("README.md", "code 2"),
    ("ship/live-validation-checklist.md", "exits with 2"),
)
LOGIN_FILES = (
    "src/pitwall/openf1/client.py",
    "src/pitwall/openf1/auth.py",
    "src/pitwall/openf1/pacer.py",
    "src/pitwall/openf1/errors.py",
    "scripts/live_probe.py",
    "scripts/live_probe_checks.py",
    "scripts/derive_access_literals.py",
)
# The marker is built from two parts, so this file holds no line that G12 would flag.
SUPPRESSION_MARKER = "no" + "qa:"
NAME_HOLDERS = ["scripts/derive_access_literals.py", "src/pitwall/openf1/auth.py"]
PAIR_LINE = re.compile(
    r"^step (\d+): red parent=([0-9a-f]{7,40}) tree=([0-9a-f]{7,40}) -> green=([0-9a-f]{7,40})$", re.M
)
EXPECTED_STEPS = list(range(1, 18))


def _utf8_sentences(text: str) -> list[str]:
    return [part for part in re.split(r"(?<=\.)\s+", text) if "UTF-8" in part]


def derive_utf8_sentences() -> None:
    print("7g. one sentence in each document about a login value that is not UTF-8")
    for relative, ending in UTF8_DOCS:
        found = _utf8_sentences((REPO_ROOT / relative).read_text(encoding="utf-8"))
        sentence = found[0] if len(found) == 1 else ""
        needs = ("OPENF1_USERNAME", "OPENF1_PASSWORD", "UTF-8", ending)
        compare(f"{relative} sentence names {needs}", [True] * len(needs), [word in sentence for word in needs])


def _reasonless_lines(relative: str) -> list[str]:
    lines = (REPO_ROOT / relative).read_text(encoding="utf-8").splitlines()
    return [
        f"{relative}:{number}"
        for number, line in enumerate(lines, 1)
        if SUPPRESSION_MARKER in line and not re.search(SUPPRESSION_MARKER + r"[^\n]*? - \S", line)
    ]


def derive_scans() -> None:
    print("7h. scans of AC-38 (a suppression without a reason) and AC-39 (the names in two files)")
    reasonless = [hit for relative in LOGIN_FILES for hit in _reasonless_lines(relative)]
    compare("suppressions without a reason in the seven files", [], reasonless)
    for name in ("OPENF1_USERNAME", "OPENF1_PASSWORD"):
        holders = sorted(
            str(path.relative_to(REPO_ROOT))
            for folder in ("src", "scripts")
            for path in (REPO_ROOT / folder).rglob("*.py")
            if name in path.read_text(encoding="utf-8")
        )
        compare(f"python files under src and scripts that type {name}", NAME_HOLDERS, holders)


def _git_object_type(sha: str) -> str:
    done = subprocess.run(  # noqa: S603 - fixed git command, the sha comes from our own notes
        ["git", "cat-file", "-t", sha],  # noqa: S607 - git on the PATH
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return done.stdout.strip() or "missing"


def derive_pairs() -> None:
    print("7i. the pair table of notes-2.md: each commit and each tree id resolves")
    text = NOTES_2.read_text(encoding="utf-8") if NOTES_2.exists() else ""
    pairs = {int(step): (parent, tree, green) for step, parent, tree, green in PAIR_LINE.findall(text)}
    compare("steps with a pair line", EXPECTED_STEPS, sorted(pairs))
    for step in sorted(pairs):
        parent, tree, green = pairs[step]
        compare(
            f"step {step} parent, tree, green",
            ["commit", "tree", "commit"],
            [_git_object_type(x) for x in (parent, tree, green)],
        )


def derive_cycle2() -> None:
    print("7. cycle 2 literals")
    derive_lifetimes()
    derive_tokens()
    derive_unexpected()
    derive_credentials_repr()
    derive_encoding()
    derive_login_pattern()
    derive_utf8_sentences()
    derive_scans()
    derive_pairs()


def main() -> int:
    derive_strings()
    derive_checklist()
    derive_budget()
    derive_sizes()
    derive_cycle2()
    failed = results.count(False)
    print(f"{len(results)} comparisons, {failed} mismatched")
    print("MATCH VERDICT: SUCCESS" if failed == 0 else "MATCH VERDICT: FAILED")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
