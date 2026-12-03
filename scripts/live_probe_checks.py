"""Verdicts for the live probe: turn a recorded ledger into checklist results.

scripts/live_probe.py drives the real app through a live session and appends
four kinds of record to a JSON-lines ledger:

    http    one OpenF1 request      kind, phase, ts, method, path, query, status,
                                    elapsed_ms, bytes, records, error, detail,
                                    injected (and session, for /v1/sessions)
    sample  what the screen showed  kind, run, ts, status, changed, table_shown,
                                    table_rows, map_shown, map_caption
    watch   one discovery poll      kind, ts, outcome, session_key, session_name,
                                    http_status
    event   a probe milestone       kind, ts, name, run (and the fields of that
                                    event: error, reason, return_code, settings,
                                    build, limit)

Every `ts` is an ISO 8601 UTC timestamp. This module reads those records and
decides each row of ship/live-validation-checklist.md. It does no I/O, so a
verdict can be derived again from a saved ledger (live_probe.py --analyze DIR).

Exit codes, shared with live_probe.py:

    0  live timing validated: live data inside the session, enough coverage, the
       expected session, and every requested drill passed
    1  a check failed
    2  usage error
    3  not validated: nothing failed, but the evidence is not enough
    4  OpenF1 refused access (HTTP 401 or 403) and no live data arrived
    5  OpenF1 was unreachable for the whole watch
    70 internal error in the probe
"""

import re
import statistics
from bisect import bisect_left
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from itertools import pairwise
from typing import Any, Literal

from pitwall.openf1.auth import PASSWORD_ENV, USERNAME_ENV

Record = dict[str, Any]
Verdict = Literal["pass", "fail", "not_observed"]

EXIT_VALIDATED = 0
EXIT_CHECK_FAILED = 1
EXIT_USAGE = 2
EXIT_NOT_VALIDATED = 3
EXIT_ACCESS_DENIED = 4
EXIT_UNREACHABLE = 5
EXIT_INTERNAL = 70
EXIT_MEANINGS: dict[int, str] = {
    EXIT_VALIDATED: "live timing validated",
    EXIT_CHECK_FAILED: "a check failed",
    EXIT_USAGE: "usage error",
    EXIT_NOT_VALIDATED: "not validated: the evidence is not enough",
    EXIT_ACCESS_DENIED: "OpenF1 refused access and no live data arrived",
    EXIT_UNREACHABLE: "OpenF1 was unreachable for the whole watch",
    EXIT_INTERNAL: "internal error in the probe",
}

MAX_SAMPLE_GAP_S = 90.0
MIN_COVERAGE = 0.6
REJOIN_LIMIT_S = 120.0
LAG_AHEAD_LIMIT_S = -5.0
TITLE_LIMIT = 120

SESSIONS_PATH = "/v1/sessions"
DENIED_STATUSES = (401, 403)


def is_token_path(path: str) -> bool:
    """True when a URL path has a segment equal to `token`, in any letter case."""
    return any(segment.lower() == "token" for segment in path.split("/"))


@dataclass(frozen=True)
class Check:
    """One checklist row with its verdict and the evidence behind it."""

    check_id: str
    title: str
    verdict: Verdict
    evidence: str


@dataclass(frozen=True)
class Limits:
    """A documented OpenF1 rate limit tier."""

    name: str
    per_minute: int
    per_second: int


FREE_LIMITS = Limits("free", per_minute=30, per_second=3)
SPONSOR_LIMITS = Limits("sponsor", per_minute=60, per_second=6)


@dataclass(frozen=True)
class Summary:
    """Every check, the request statistics, and the exit code they imply."""

    checks: tuple[Check, ...]
    stats: dict[str, Any]
    exit_code: int


_CLOCK = r"\d{2}:\d{2}:\d{2}"
_RETRY = r"(?: · retrying \(\d+\))?"
_VIEW = r"(?: · view: .+)?"
_LOGIN_HINT = rf"(?: Check {USERNAME_ENV} and {PASSWORD_ENV}\.)?"
# One row per status string in ship/live-validation-checklist.md. A status that
# matches no row fails the vocabulary check, so a new app status must be added
# to the checklist and to this table in the same change.
STATUS_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("connecting", re.compile(r"Connecting to live session…")),
    ("not_live", re.compile(r"No live session — start pitwall with --live or --replay <fixtures-dir>\.")),
    ("waiting", re.compile(rf"Live: .+ — waiting for data…{_RETRY}")),
    ("ticking", re.compile(rf"Live · data to {_CLOCK} UTC{_RETRY}{_VIEW}")),
    ("ended", re.compile(rf"Live ended · data to {_CLOCK} UTC{_VIEW}")),
    ("unreachable", re.compile(r"Live unavailable — could not reach OpenF1\.")),
    ("no_session", re.compile(r"Live unavailable — no session found\.")),
    ("upcoming", re.compile(r"Live: .+ has not started — begins \d{2}:\d{2} UTC\.")),
    ("session_ended", re.compile(r"Live unavailable — latest session \(.+\) ended \d{2}:\d{2} UTC\.")),
    ("refused", re.compile(r"Live unavailable — OpenF1 refused access \(HTTP (?:401|403)\)\. .+")),
    (
        "login_failed",
        re.compile(rf"Live unavailable — OpenF1 login failed \(HTTP \d{{3}}\)\.{_LOGIN_HINT}"),
    ),
    ("stopped_refused", re.compile(r"Live stopped — OpenF1 (?:refused access|login failed) \(HTTP \d{3}\)\.")),
)
# States in which the app has correctly found that no session is open.
NO_SESSION_STATES = frozenset({"connecting", "upcoming", "session_ended", "not_live"})
_RETRY_NUMBER = re.compile(r" · retrying \((\d+)\)")
_DATA_HEAD = re.compile(rf"data to ({_CLOCK}) UTC")
_NUMERIC_KEY = re.compile(r"(?:^|&)session_key=(\d+)(?:&|$)")


def classify_status(status: str) -> str | None:
    """Name the checklist state a status string belongs to, or None when it matches no row."""
    for state, pattern in STATUS_PATTERNS:
        if pattern.fullmatch(status):
            return state
    return None


def retry_count(status: str) -> int:
    """Read N from a ` · retrying (N)` suffix; 0 when the status has no suffix."""
    match = _RETRY_NUMBER.search(status)
    return int(match.group(1)) if match else 0


def data_head(status: str, sampled_at: datetime) -> datetime | None:
    """Resolve the `data to HH:MM:SS UTC` clock time in a status to a full timestamp.

    The status carries no date. The data head is at most hours from the sample
    time, so the nearest date wins: a head that reads 23:59:58 in a sample taken
    at 00:00:05 belongs to the previous day.
    """
    match = _DATA_HEAD.search(status)
    if match is None:
        return None
    # The clock in the status is UTC, so its date must come from the UTC date
    # of the sample, whatever offset the sample was written with.
    sampled_at = sampled_at.astimezone(UTC)
    head = datetime.combine(sampled_at.date(), time.fromisoformat(match.group(1)), tzinfo=UTC)
    half_day = timedelta(hours=12)
    if head - sampled_at > half_day:
        return head - timedelta(days=1)
    if sampled_at - head > half_day:
        return head + timedelta(days=1)
    return head


def max_in_window(times: Iterable[datetime], window_s: float) -> int:
    """Count the most events inside any half-open window of `window_s` seconds."""
    if window_s <= 0:
        raise ValueError(f"window_s must be positive, got {window_s}")  # noqa: TRY003 - one-off argument guard
    ordered = sorted(times)
    window = timedelta(seconds=window_s)
    best = 0
    start = 0
    # Loop bound: `end` visits each event once and `start` only moves forward,
    # stopping at `end` because an event is never a full window after itself.
    for end, moment in enumerate(ordered):
        while moment - ordered[start] >= window:
            start += 1
        best = max(best, end - start + 1)
    return best


def _when(record: Record) -> datetime:
    return datetime.fromisoformat(record["ts"])


def _of_kind(records: Iterable[Record], kind: str) -> list[Record]:
    return [record for record in records if record.get("kind") == kind]


def _run_requests(records: Iterable[Record]) -> list[Record]:
    """Requests made while the app ran, including the outages the probe injected."""
    requests = [r for r in _of_kind(records, "http") if str(r.get("phase", "")).startswith("run")]
    return sorted(requests, key=_when)


def _app_requests(records: Iterable[Record]) -> list[Record]:
    """Requests the app really sent to OpenF1: no watch polls, no injected outages."""
    return [r for r in _run_requests(records) if not r.get("injected")]


def _samples(records: Iterable[Record]) -> list[Record]:
    return [r for r in _of_kind(records, "sample") if isinstance(r.get("status"), str)]


def _probe_start(records: Iterable[Record]) -> Record:
    """The first probe_start event, or an empty record for a ledger that has none."""
    return next((r for r in _of_kind(records, "event") if r.get("name") == "probe_start"), {})


def _probe_settings(records: Iterable[Record]) -> Record:
    settings = _probe_start(records).get("settings")
    return settings if isinstance(settings, dict) else {}


def _failed(record: Record) -> bool:
    """True when the app's client treats the request as a failure; a 404 is an empty result."""
    return record.get("status") not in (200, 404)


def _count(number: int, noun: str) -> str:
    if number == 1:
        return f"{number} {noun}"
    return f"{number} {noun}es" if noun.endswith("s") else f"{number} {noun}s"


def check_discovery(records: Sequence[Record]) -> Check:
    """Checklist row 1: discover with session_key=latest, then give every stream the numeric key."""
    title = "Discovery uses latest, streams use the numeric key"
    requests = [r for r in _app_requests(records) if not is_token_path(r["path"])]
    streams = [r for r in requests if r["path"] != SESSIONS_PATH]
    if not streams:
        return Check("discovery", title, "not_observed", "the app sent no stream request")
    first_by_phase: dict[str, Record] = {}
    for request in requests:
        first_by_phase.setdefault(request["phase"], request)
    for phase, first in first_by_phase.items():
        if (first["path"], first["query"]) != (SESSIONS_PATH, "session_key=latest"):
            evidence = f"{phase} started with {first['path']}?{first['query']}, not {SESSIONS_PATH}?session_key=latest"
            return Check("discovery", title, "fail", evidence)
    keys = {match.group(1) for r in streams if (match := _NUMERIC_KEY.search(r["query"]))}
    literal = [r for r in streams if not _NUMERIC_KEY.search(r["query"])]
    if literal:
        evidence = (
            f"{_count(len(literal), 'stream request')} had no numeric session_key, "
            f"first: {literal[0]['path']}?{literal[0]['query']}"
        )
        return Check("discovery", title, "fail", evidence)
    evidence = f"{_count(len(streams), 'stream request')}, all with session_key {', '.join(sorted(keys))}"
    return Check("discovery", title, "pass", evidence)


def check_cadence(records: Sequence[Record], limits: Limits) -> tuple[Check, Check]:
    """Checklist row 2: the app's request rate stays inside the documented OpenF1 limits."""
    times = [_when(r) for r in _app_requests(records)]
    spans = (
        ("cadence_minute", "minute", 60.0, limits.per_minute),
        ("cadence_second", "second", 1.0, limits.per_second),
    )
    checks: list[Check] = []
    for check_id, unit, window_s, limit in spans:
        title = f"Request rate per {unit} is inside the {limits.name} limit"
        if not times:
            checks.append(Check(check_id, title, "not_observed", "the app sent no request"))
            continue
        peak = max_in_window(times, window_s)
        evidence = (
            f"{_count(len(times), 'app request')}; peak {peak} in any {window_s:g} s window; "
            f"documented {limits.name} limit {limit}"
        )
        checks.append(Check(check_id, title, "pass" if peak <= limit else "fail", evidence))
    return checks[0], checks[1]


def check_rate_limited(records: Sequence[Record]) -> Check:
    """OpenF1 never answered HTTP 429, to the app or to the probe's own polls."""
    title = "No HTTP 429 from OpenF1"
    requests = _of_kind(records, "http")
    if not requests:
        return Check("rate_limited", title, "not_observed", "no request was recorded")
    limited = [r for r in requests if r.get("status") == 429]
    if limited:
        evidence = f"{_count(len(limited), 'request')} got HTTP 429, first at {limited[0]['ts']}"
        return Check("rate_limited", title, "fail", evidence)
    return Check("rate_limited", title, "pass", f"0 of {_count(len(requests), 'request')} got HTTP 429")


def check_access(records: Sequence[Record]) -> Check:
    """OpenF1 never refused a request with HTTP 401 or 403."""
    title = "OpenF1 serves the app during the session"
    requests = _of_kind(records, "http")
    if not requests:
        return Check("access", title, "not_observed", "no request was recorded")
    denied = sorted((r for r in requests if r.get("status") in DENIED_STATUSES), key=_when)
    if not denied:
        return Check("access", title, "pass", f"0 of {_count(len(requests), 'request')} were refused")
    codes = "/".join(str(code) for code in sorted({r["status"] for r in denied}))
    detail = next((r["detail"] for r in denied if r.get("detail")), None)
    said = f"; the server said: {detail}" if detail else ""
    evidence = (
        f"{_count(len(denied), 'request')} refused with HTTP {codes} from {denied[0]['ts']} to {denied[-1]['ts']}{said}"
    )
    return Check("access", title, "fail", evidence)


def _normalize(status: str) -> str:
    """Replace the changing parts of a status so equal forms group together."""
    status = re.sub(_CLOCK, "HH:MM:SS", status)
    status = re.sub(r"\d{2}:\d{2}(?= UTC)", "HH:MM", status)
    return re.sub(r"retrying \(\d+\)", "retrying (N)", status)


def check_status_vocabulary(records: Sequence[Record]) -> Check:
    """Checklist row 5: every status the screen showed is a string from the verification table."""
    title = "Every status string is in the checklist table"
    samples = _samples(records)
    if not samples:
        return Check("status_vocabulary", title, "not_observed", "the app showed no status")
    unknown = list(dict.fromkeys(s["status"] for s in samples if classify_status(s["status"]) is None))
    if unknown:
        shown = "; ".join(repr(text) for text in unknown[:5])
        return Check("status_vocabulary", title, "fail", f"{_count(len(unknown), 'unknown status string')}: {shown}")
    forms = len({_normalize(s["status"]) for s in samples})
    return Check("status_vocabulary", title, "pass", f"{_count(forms, 'status form')}, all in the table")


def check_live_data(records: Sequence[Record]) -> Check:
    """The screen reached the data-bearing status and the timing table had rows."""
    title = "The app showed live timing data"
    samples = _samples(records)
    if not samples:
        return Check("live_data", title, "not_observed", "the app showed no status")
    ticking = [s for s in samples if classify_status(s["status"]) == "ticking"]
    if not ticking:
        last = samples[-1]["status"]
        # An app that says "not started" or "ended" is right when no session is
        # open: that is no evidence about live data in either direction.
        if {classify_status(s["status"]) for s in samples} <= NO_SESSION_STATES:
            return Check("live_data", title, "not_observed", f"the app found no open session; last status: {last}")
        evidence = f"no data-bearing status in {_count(len(samples), 'sample')}; last status: {last!r}"
        return Check("live_data", title, "fail", evidence)
    rows = max((int(s.get("table_rows") or 0) for s in ticking if s.get("table_shown")), default=0)
    if rows == 0:
        return Check(
            "live_data", title, "fail", f"data arrived at {ticking[0]['ts']} but the timing table stayed empty"
        )
    evidence = (
        f"first data at {ticking[0]['ts']}; {_count(len(ticking), 'data-bearing sample')}; up to {rows} table rows"
    )
    return Check("live_data", title, "pass", evidence)


def check_data_lag(
    records: Sequence[Record],
    session_start: datetime | None,
    session_end: datetime | None,
    max_median_lag_s: float = 120.0,
) -> Check:
    """During the session, the data head on screen stays close to the wall clock."""
    title = "Data head keeps up with the clock during the session"
    if session_start is None or session_end is None:
        return Check("data_lag", title, "not_observed", "the session times are unknown")
    lags: list[float] = []
    for sample in _samples(records):
        moment = _when(sample)
        # Only a sample taken when the status changed measures feed latency. A
        # heartbeat sample repeats an old head, so its lag grows with quiet time.
        if not sample.get("changed", True) or not session_start <= moment <= session_end:
            continue
        head = data_head(sample["status"], moment)
        if head is not None and classify_status(sample["status"]) == "ticking":
            lags.append((moment - head).total_seconds())
    if not lags:
        return Check("data_lag", title, "not_observed", "no data-bearing status changed inside the session window")
    if min(lags) < LAG_AHEAD_LIMIT_S:
        evidence = (
            f"the data head was {-min(lags):.0f} s ahead of the clock in {_count(len(lags), 'sample')}; "
            "the clock or the time parsing is wrong"
        )
        return Check("data_lag", title, "fail", evidence)
    median = statistics.median(lags)
    evidence = (
        f"median {median:.0f} s, max {max(lags):.0f} s over {_count(len(lags), 'sample')}; limit {max_median_lag_s:g} s"
    )
    return Check("data_lag", title, "pass" if median <= max_median_lag_s else "fail", evidence)


def check_unexplained_retry(records: Sequence[Record], window_s: float = 90.0) -> Check:
    """Checklist row 4: a retry status follows a failed request; a 404 alone never causes one.

    A retry status with no failed request before it means a response arrived
    with HTTP 200 and the app could not use it (a payload the parser rejects).
    """
    title = "Each retry status follows a failed request"
    samples = _samples(records)
    if not samples:
        return Check("unexplained_retry", title, "not_observed", "the app showed no status")
    failures = [_when(r) for r in _run_requests(records) if _failed(r)]
    window = timedelta(seconds=window_s)
    retries = [s for s in samples if retry_count(s["status"]) > 0]
    unexplained: list[Record] = []
    for sample in retries:
        moment = _when(sample)
        index = bisect_left(failures, moment - window)
        if index == len(failures) or failures[index] > moment:
            unexplained.append(sample)
    if unexplained:
        first = unexplained[0]
        evidence = (
            f"{_count(len(unexplained), 'retry status')} had no failed request in the {window_s:g} s before, "
            f"first at {first['ts']}: {first['status']!r}"
        )
        return Check("unexplained_retry", title, "fail", evidence)
    not_found = sum(1 for r in _app_requests(records) if r.get("status") == 404)
    shown = (
        "no retry status was shown"
        if not retries
        else f"{_count(len(retries), 'retry status')}, each after a failed request"
    )
    evidence = f"{shown}; {_count(not_found, 'HTTP 404 response')} treated as empty"
    return Check("unexplained_retry", title, "pass", evidence)


def check_map(records: Sequence[Record]) -> Check:
    """Checklist row 3: the map may legitimately never appear, so its absence is not a failure."""
    title = "Track map appeared"
    samples = _samples(records)
    shown = [s for s in samples if s.get("map_shown")]
    if not shown:
        evidence = "the map never appeared; the checklist allows this when location data lags"
        return Check("map", title, "not_observed", evidence)
    ticking = [s for s in samples if classify_status(s["status"]) == "ticking"]
    origin = _when(ticking[0]) if ticking else _when(samples[0])
    delay = (_when(shown[0]) - origin).total_seconds()
    return Check("map", title, "pass", f"map first shown at {shown[0]['ts']}, {delay:.0f} s after the first data")


def check_map_caption(records: Sequence[Record]) -> Check:
    """The map caption names the circuit of the session OpenF1 reported, not a fixed one."""
    title = "Map caption names the session circuit"
    captions = [s.get("map_caption") or "" for s in _samples(records) if s.get("map_shown")]
    places = list(dict.fromkeys(caption.split(" · ")[0] for caption in captions if caption))
    if not places:
        return Check("map_caption", title, "not_observed", "the map never showed a caption")
    names: set[str] = set()
    for request in _of_kind(records, "http"):
        meta = request.get("session") or {}
        names.update(str(meta[key]) for key in ("circuit_short_name", "location") if meta.get(key))
    if not names:
        return Check("map_caption", title, "not_observed", "the session circuit is unknown")
    wrong = [place for place in places if place not in names]
    if wrong:
        evidence = f"the caption says {wrong[0]!r}; the session circuit is {' / '.join(sorted(names))}"
        return Check("map_caption", title, "fail", evidence)
    return Check("map_caption", title, "pass", f"the caption says {places[0]!r}")


def check_outage_drill(records: Sequence[Record]) -> Check:
    """Failure drill: in an injected outage the table stays, a retry shows, then the status recovers."""
    title = "Outage drill: retry shown, then recovery"
    events = _of_kind(records, "event")
    start = next((_when(e) for e in events if e.get("name") == "outage_start"), None)
    end = next((_when(e) for e in events if e.get("name") == "outage_end"), None)
    if start is None:
        # An outage window that passed with no app run in it leaves no event.
        asked = _probe_settings(records).get("outage_at")
        evidence = "the app was not running in the outage window" if asked else "no outage was injected"
        return Check("outage_drill", title, "not_observed", evidence)
    samples = _samples(records)
    before = [s for s in samples if _when(s) < start and classify_status(s["status"]) == "ticking"]
    if not before:
        return Check("outage_drill", title, "not_observed", "the app showed no data before the outage")
    if end is None:
        return Check("outage_drill", title, "not_observed", "the run stopped before the outage ended")
    # The whole drill must come from the run that had data before the outage:
    # a restarted app that shows data again proves nothing about recovery.
    run = max(before, key=_when).get("run")
    met = [r for r in _of_kind(records, "http") if r.get("injected") and r.get("phase") == f"run-{run}"]
    if not met:
        return Check("outage_drill", title, "not_observed", f"no request of run {run} met the outage")
    after_start = [s for s in samples if _when(s) >= start and s.get("run") == run]
    retries = [s for s in after_start if retry_count(s["status"]) > 0]
    if not retries:
        return Check("outage_drill", title, "fail", "the app showed no retry status during the outage")
    hidden = [s for s in after_start if _when(s) <= end and not s.get("table_shown")]
    if hidden:
        evidence = f"the timing table disappeared during the outage at {hidden[0]['ts']}"
        return Check("outage_drill", title, "fail", evidence)
    recovered = [
        s
        for s in after_start
        if _when(s) > end and classify_status(s["status"]) == "ticking" and retry_count(s["status"]) == 0
    ]
    if not recovered:
        return Check("outage_drill", title, "fail", f"the status did not recover in run {run} after the outage ended")
    peak = max(retry_count(s["status"]) for s in retries)
    delay = (_when(recovered[0]) - end).total_seconds()
    evidence = f"retry shown at {retries[0]['ts']} (peak {peak}); recovered {delay:.0f} s after the outage ended"
    return Check("outage_drill", title, "pass", evidence)


def check_crash(records: Sequence[Record]) -> Check:
    """No app run ended with an unhandled error, a non-zero return code, or a probe timeout."""
    title = "The app ran without an unhandled error"
    events = _of_kind(records, "event")
    broken = next((e for e in events if e.get("name") == "probe_error"), None)
    if broken is not None:
        return Check("crash", title, "fail", f"the probe itself failed: {broken.get('error')}")
    errors = [e for e in events if e.get("name") == "run_error"]
    if errors:
        return Check("crash", title, "fail", f"{_count(len(errors), 'run')} raised: {errors[0].get('error')}")
    bad_exit = [e for e in events if e.get("name") == "run_end" and e.get("return_code") not in (None, 0)]
    if bad_exit:
        evidence = f"run {bad_exit[0].get('run')} ended with return code {bad_exit[0]['return_code']}"
        return Check("crash", title, "fail", evidence)
    if any(e.get("name") == "probe_timeout" for e in events):
        return Check("crash", title, "fail", "the probe timed out and stopped the session early")
    runs = [e for e in events if e.get("name") == "run_start"]
    if not runs:
        return Check("crash", title, "not_observed", "the app never ran")
    return Check("crash", title, "pass", f"{_count(len(runs), 'run')} finished without an unhandled error")


def check_record_limit(records: Sequence[Record]) -> Check:
    """The ledger stayed under its record cap, so nothing after the cap was dropped."""
    title = "The ledger did not hit its record limit"
    full = next((e for e in _of_kind(records, "event") if e.get("name") == "ledger_full"), None)
    if full is not None:
        return Check("record_limit", title, "fail", f"the ledger reached its limit of {full.get('limit')} records")
    return Check("record_limit", title, "pass", _count(len(records), "record"))


def check_session(records: Sequence[Record]) -> Check:
    """Every session the app discovered is the one the schedule expected."""
    title = "The app followed the expected session"
    expected = _probe_settings(records).get("session")
    if expected is None:
        return Check("session", title, "not_observed", "no expected session key was set")
    answers = [r for r in _run_requests(records) if r["path"] == SESSIONS_PATH and r.get("status") == 200]
    observed = [
        r["session"]["session_key"]
        for r in answers
        if isinstance(r.get("session"), dict) and r["session"].get("session_key") is not None
    ]
    if not observed:
        return Check("session", title, "not_observed", "no session answer was recorded during a run")
    wrong = next((key for key in observed if str(key) != str(expected)), None)
    if wrong is not None:
        return Check("session", title, "fail", f"expected session key {expected}, the app discovered {wrong}")
    return Check("session", title, "pass", f"{_count(len(observed), 'answer')}, all session key {expected}")


def _covered_seconds(samples: Sequence[Record], start: datetime, end: datetime) -> float:
    """Sum the short gaps between consecutive data-bearing samples of one run inside the window."""
    by_run: dict[Any, list[Record]] = {}
    for sample in sorted(samples, key=_when):
        by_run.setdefault(sample.get("run"), []).append(sample)
    covered = 0.0
    for run_samples in by_run.values():
        # Loop bound: one pass per adjacent pair of recorded samples.
        for first, second in pairwise(run_samples):
            both_live = classify_status(first["status"]) == "ticking" == classify_status(second["status"])
            inside = start <= _when(first) and _when(second) <= end
            gap = (_when(second) - _when(first)).total_seconds()
            if both_live and inside and gap <= MAX_SAMPLE_GAP_S:
                covered += gap
    return covered


def check_coverage(records: Sequence[Record], session_start: datetime | None, session_end: datetime | None) -> Check:
    """How much of the session window the screen showed live data; thin coverage is not a failure."""
    title = "Live data covered most of the session window"
    if session_start is None or session_end is None or session_end <= session_start:
        return Check("coverage", title, "not_observed", "the session times are unknown")
    window_s = (session_end - session_start).total_seconds()
    samples = _samples(records)
    live_inside = [
        s for s in samples if classify_status(s["status"]) == "ticking" and session_start <= _when(s) <= session_end
    ]
    if not live_inside:
        return Check("coverage", title, "not_observed", "no data-bearing sample lies inside the session window")
    share = _covered_seconds(samples, session_start, session_end) / window_s
    evidence = f"live data on screen for {share:.0%} of the session window; minimum {MIN_COVERAGE:.0%}"
    return Check("coverage", title, "pass" if share >= MIN_COVERAGE else "not_observed", evidence)


def check_rejoin(records: Sequence[Record]) -> Check:
    """After a planned restart, the new run shows live data soon."""
    title = "Rejoin: the restarted app shows live data"
    events = _of_kind(records, "event")
    ended = next((e for e in events if e.get("name") == "run_end" and e.get("reason") == "rejoin"), None)
    if ended is None:
        return Check("rejoin", title, "not_observed", "no run ended for a rejoin")
    next_run = ended.get("run", 0) + 1
    started = next((e for e in events if e.get("name") == "run_start" and e.get("run") == next_run), None)
    if started is None:
        return Check("rejoin", title, "fail", f"run {next_run} never started after the rejoin")
    live = [s for s in _samples(records) if s.get("run") == next_run and classify_status(s["status"]) == "ticking"]
    delays = sorted((_when(s) - _when(started)).total_seconds() for s in live)
    if not delays or delays[0] > REJOIN_LIMIT_S:
        evidence = f"run {next_run} showed no live data within {REJOIN_LIMIT_S:g} s of its start"
        return Check("rejoin", title, "fail", evidence)
    return Check("rejoin", title, "pass", f"run {next_run} showed live data {delays[0]:.0f} s after its start")


def _statuses_seen(records: Sequence[Record]) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for sample in _samples(records):
        form = _normalize(sample["status"])
        entry = seen.setdefault(
            form,
            {"status": form, "state": classify_status(sample["status"]), "first_ts": sample["ts"], "samples": 0},
        )
        entry["samples"] += 1
    return list(seen.values())


def _latency(requests: Sequence[Record]) -> dict[str, float]:
    elapsed = sorted(float(r["elapsed_ms"]) for r in requests if r.get("status") == 200 and r.get("elapsed_ms"))
    if not elapsed:
        return {}
    p95 = elapsed[min(len(elapsed) - 1, int(0.95 * len(elapsed)))]
    return {"p50": statistics.median(elapsed), "p95": p95, "max": elapsed[-1]}


def _stats(records: Sequence[Record]) -> dict[str, Any]:
    requests = _of_kind(records, "http")
    by_status = Counter("error" if r.get("status") is None else str(r["status"]) for r in requests)
    stamps = sorted(r["ts"] for r in records if "ts" in r)
    return {
        "first_ts": stamps[0] if stamps else None,
        "last_ts": stamps[-1] if stamps else None,
        "requests_total": len(requests),
        "requests_by_status": dict(by_status),
        "requests_by_path": dict(Counter(r["path"] for r in requests)),
        "bytes_total": sum(int(r.get("bytes") or 0) for r in requests),
        "latency_ms": _latency(requests),
        "watch_outcomes": dict(Counter(str(w.get("outcome")) for w in _of_kind(records, "watch"))),
        "statuses_seen": _statuses_seen(records),
        "build": _probe_start(records).get("build"),
    }


def _validated(records: Sequence[Record], verdicts: dict[str, Verdict]) -> bool:
    """True when live data, coverage, the session, and every requested drill all hold."""
    settings = _probe_settings(records)
    drills = (("outage_at", "outage_drill"), ("rejoin_at", "rejoin"))
    drills_passed = all(verdicts[check] == "pass" for setting, check in drills if settings.get(setting))
    return (
        verdicts["data_lag"] != "not_observed"
        and verdicts["coverage"] == "pass"
        and verdicts["session"] != "fail"
        and drills_passed
    )


def _exit_code(records: Sequence[Record], checks: Sequence[Check]) -> int:
    verdicts = {check.check_id: check.verdict for check in checks}
    # A probe defect voids the run: code 1 would claim the app failed.
    if any(e.get("name") == "probe_error" for e in _of_kind(records, "event")):
        return EXIT_INTERNAL
    if verdicts["access"] == "fail" and verdicts["data_lag"] == "not_observed":
        return EXIT_ACCESS_DENIED
    if "fail" in verdicts.values():
        return EXIT_CHECK_FAILED
    app_ran = any(e.get("name") == "run_start" for e in _of_kind(records, "event"))
    outcomes = [w.get("outcome") for w in _of_kind(records, "watch")]
    if not app_ran and outcomes and all(outcome == "unreachable" for outcome in outcomes):
        return EXIT_UNREACHABLE
    return EXIT_VALIDATED if _validated(records, verdicts) else EXIT_NOT_VALIDATED


def analyze(
    records: Sequence[Record],
    limits: Limits,
    session_start: datetime | None,
    session_end: datetime | None,
    *,
    max_median_lag_s: float = 120.0,
) -> Summary:
    """Run every check over a ledger and derive the exit code."""
    minute, second = check_cadence(records, limits)
    checks = (
        check_crash(records),
        check_record_limit(records),
        check_access(records),
        check_session(records),
        check_discovery(records),
        minute,
        second,
        check_rate_limited(records),
        check_status_vocabulary(records),
        check_live_data(records),
        check_data_lag(records, session_start, session_end, max_median_lag_s),
        check_coverage(records, session_start, session_end),
        check_unexplained_retry(records),
        check_map(records),
        check_map_caption(records),
        check_outage_drill(records),
        check_rejoin(records),
    )
    return Summary(checks=checks, stats=_stats(records), exit_code=_exit_code(records, checks))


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
