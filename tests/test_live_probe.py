"""Behavior tests for the unattended live probe (scripts/live_probe.py)."""

import argparse
import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import wrap_transport
from live_probe import (
    DENIED_STOP_S,
    MAX_RUNS,
    Ledger,
    Outage,
    Plan,
    Probe,
    RecordingTransport,
    build_plan,
    main,
    make_app_factory,
    parse_args,
    probe_session,
    probe_start_record,
    read_ledger,
    watch_once,
    write_report,
)
from live_probe_checks import FREE_LIMITS, SPONSOR_LIMITS, analyze

SESSION_START = datetime(2026, 5, 24, 19, 0, tzinfo=UTC)
SESSION_END = datetime(2026, 5, 24, 21, 0, tzinfo=UTC)
IN_SESSION = datetime(2026, 5, 24, 20, 32, 35, tzinfo=UTC)
MONTREAL = {
    "session_key": 11291,
    "meeting_key": 1285,
    "session_name": "Race",
    "session_type": "Race",
    "date_start": "2026-05-24T19:00:00+00:00",
    "date_end": "2026-05-24T21:00:00+00:00",
    "circuit_short_name": "Montreal",
    "location": "Montréal",
}
STREAMS = ("drivers", "stints", "position", "intervals", "laps", "pit", "race_control", "location")
BUILD = {"version": "0.3.0", "commit": None, "dirty": None}
POSITION_URL = "https://api.openf1.org/v1/position?session_key=11291&date%3E2026-05-24T20:00:00"
REQUEST_LATENCY_S = 0.4


class FakeTime:
    """Discrete-event time for probe tests.

    The probe's own sleep drives the clock. A sleep the app makes waits until
    the clock reaches its wake time, so app ticks and probe samples interleave
    in a fixed order with no real waiting.
    """

    def __init__(self, start: datetime) -> None:
        self.now = start
        self.registered = 0
        self._sleepers: list[tuple[datetime, asyncio.Future[None]]] = []

    def clock(self) -> datetime:
        return self.now

    def pass_time(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)

    async def app_sleep(self, seconds: float) -> None:
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._sleepers.append((self.now + timedelta(seconds=seconds), future))
        self.registered += 1
        await future

    async def sleep(self, seconds: float) -> None:
        self.pass_time(seconds)
        due = [future for wake, future in self._sleepers if wake <= self.now]
        self._sleepers = [(wake, future) for wake, future in self._sleepers if wake > self.now]
        registered = self.registered
        for future in due:
            # A run that already stopped leaves its cancelled sleep behind.
            if not future.done():
                future.set_result(None)
        # Bounded wait: let the woken app work until it sleeps again. 5,000
        # loop turns is far more than one app tick needs.
        for _ in range(5000 if due else 5):
            await asyncio.sleep(0)
            if due and self.registered > registered:
                break


def openf1_handler(excerpt_dir: Path, fake: FakeTime, *, refuse_after: int | None = None):
    """Serve the Montreal excerpt: the session, then each stream once per discovery, then 404.

    With `refuse_after`, every request after that many answers gets HTTP 401.
    """
    served: set[str] = set()
    answered = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal answered
        fake.pass_time(REQUEST_LATENCY_S)
        answered += 1
        if refuse_after is not None and answered > refuse_after:
            return httpx.Response(401, json={"detail": "Live session in progress"})
        name = request.url.path.rsplit("/", 1)[-1]
        if name == "sessions":
            served.clear()
            return httpx.Response(200, json=[MONTREAL])
        if name in STREAMS and name not in served:
            served.add(name)
            body = (excerpt_dir / f"{name}.json").read_bytes()
            return httpx.Response(200, content=body, headers={"content-type": "application/json"})
        return httpx.Response(404, json={"detail": "No results found."})

    return handler


def recorder(handler, tmp_path: Path, *, now: datetime = IN_SESSION, outage: Outage | None = None):
    ledger = Ledger(tmp_path / "ledger.jsonl")
    return RecordingTransport(wrap_transport(handler), ledger, lambda: now, outage=outage), ledger


async def get(transport: RecordingTransport, url: str = POSITION_URL, **kwargs: Any) -> httpx.Response:
    async with httpx.AsyncClient(transport=transport) as client:
        return await client.get(url, **kwargs)


@pytest.fixture
def build_probe(tmp_path, make_fixture_transport):
    """Build a probe on fake time with the app's season data served from fixtures."""

    def _build(make_handler, start: datetime, *, outage: Outage | None = None, app_factory=None):
        fake = FakeTime(start)
        ledger = Ledger(tmp_path / "ledger.jsonl")
        transport = RecordingTransport(wrap_transport(make_handler(fake)), ledger, fake.clock, outage=outage)
        factory = app_factory or make_app_factory(
            transport,
            db_path=str(tmp_path / "pitwall.db"),
            clock=fake.clock,
            app_sleep=fake.app_sleep,
            jolpica_transport=make_fixture_transport([]),
        )
        return Probe(ledger=ledger, transport=transport, clock=fake.clock, sleep=fake.sleep, app_factory=factory)

    return _build


def of_kind(probe: Probe, kind: str) -> list[dict[str, Any]]:
    return [record for record in probe.ledger.records if record["kind"] == kind]


def verdicts(probe: Probe, limits=SPONSOR_LIMITS) -> dict[str, str]:
    summary = analyze(probe.ledger.records, limits, SESSION_START, SESSION_END)
    return {check.check_id: check.verdict for check in summary.checks}


# --- the ledger ---------------------------------------------------------------


def test_ledger_writes_one_json_line_per_record_and_reads_them_back(tmp_path):
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.add({"kind": "sample", "status": "Live · data to 20:32:29 UTC"})
    ledger.add({"kind": "event", "name": "run_end"})

    lines = (tmp_path / "ledger.jsonl").read_text(encoding="utf-8").splitlines()

    assert len(lines) == 2
    assert "Live · data to 20:32:29 UTC" in lines[0]
    assert read_ledger(tmp_path / "ledger.jsonl") == ledger.records


def test_ledger_has_each_record_on_disk_as_soon_as_it_is_added(tmp_path):
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.add({"kind": "event", "name": "run_start"})

    assert read_ledger(tmp_path / "ledger.jsonl") == [{"kind": "event", "name": "run_start"}]


# --- the recording transport ------------------------------------------------


async def test_recording_transport_records_a_request_and_passes_the_response_through(tmp_path):
    transport, ledger = recorder(lambda request: httpx.Response(200, json=[{"a": 1}, {"a": 2}, {"a": 3}]), tmp_path)

    response = await get(transport)

    assert response.json() == [{"a": 1}, {"a": 2}, {"a": 3}]
    (record,) = ledger.records
    assert record["kind"] == "http"
    assert record["phase"] == "watch"
    assert record["ts"] == IN_SESSION.isoformat()
    assert record["method"] == "GET"
    assert record["path"] == "/v1/position"
    assert record["query"] == "session_key=11291&date%3E2026-05-24T20:00:00"
    assert record["status"] == 200
    assert record["records"] == 3
    assert record["bytes"] == len(response.content)
    assert record["error"] is None
    assert record["injected"] is False


async def test_recording_transport_tags_requests_with_the_current_phase(tmp_path):
    transport, ledger = recorder(lambda request: httpx.Response(200, json=[]), tmp_path)
    transport.phase = "run-2"

    await get(transport)

    assert ledger.records[0]["phase"] == "run-2"


async def test_recording_transport_records_the_session_metadata_of_a_sessions_response(tmp_path):
    transport, ledger = recorder(lambda request: httpx.Response(200, json=[MONTREAL]), tmp_path)

    await get(transport, "https://api.openf1.org/v1/sessions?session_key=latest")

    assert ledger.records[0]["session"] == {
        "session_key": 11291,
        "meeting_key": 1285,
        "session_name": "Race",
        "date_start": "2026-05-24T19:00:00+00:00",
        "date_end": "2026-05-24T21:00:00+00:00",
        "circuit_short_name": "Montreal",
        "location": "Montréal",
    }


async def test_recording_transport_keeps_the_start_of_a_refused_response_body(tmp_path):
    body = json.dumps({"detail": "Live session in progress. " + "x" * 1000})
    transport, ledger = recorder(lambda request: httpx.Response(401, content=body), tmp_path)

    response = await get(transport)

    assert response.status_code == 401
    record = ledger.records[0]
    assert record["status"] == 401
    assert record["detail"].startswith('{"detail": "Live session in progress.')
    assert len(record["detail"]) == 300


async def test_recording_transport_never_stores_a_token_response_or_a_request_header(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        status = 200 if request.method == "POST" else 401
        return httpx.Response(status, json={"access_token": "TOKEN-VALUE", "detail": "TOKEN-VALUE"})

    transport, ledger = recorder(handler, tmp_path)

    async with httpx.AsyncClient(transport=transport) as client:
        await client.post("https://api.openf1.org/token", data={"username": "USER-VALUE", "password": "PASS-VALUE"})
        await client.get("https://api.openf1.org/token", headers={"Authorization": "Bearer HEADER-VALUE"})
        await client.get(POSITION_URL, headers={"Authorization": "Bearer HEADER-VALUE"})

    written = (tmp_path / "ledger.jsonl").read_text(encoding="utf-8")
    assert [record["path"] for record in ledger.records] == ["/token", "/token", "/v1/position"]
    assert ledger.records[0]["detail"] is None
    assert ledger.records[1]["detail"] is None
    for secret in ("USER-VALUE", "PASS-VALUE", "HEADER-VALUE"):
        assert secret not in written
    # Only the refused non-token request kept its body. Its detail text stays;
    # the access_token value in it is redacted.
    assert written.count("TOKEN-VALUE") == 1
    assert '\\"access_token\\":\\"[REDACTED]\\"' in written


async def test_recording_transport_injects_an_outage_without_calling_openf1(tmp_path):
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=[])

    outage = Outage(IN_SESSION - timedelta(seconds=5), IN_SESSION + timedelta(seconds=5))
    transport, ledger = recorder(handler, tmp_path, outage=outage)

    with pytest.raises(httpx.ConnectError):
        await get(transport)

    assert calls == []
    assert ledger.records[0]["injected"] is True
    assert ledger.records[0]["error"] == "ConnectError"
    assert ledger.records[0]["status"] is None


async def test_recording_transport_sends_requests_outside_the_outage_window(tmp_path):
    outage = Outage(IN_SESSION + timedelta(seconds=5), IN_SESSION + timedelta(seconds=10))
    transport, ledger = recorder(lambda request: httpx.Response(200, json=[]), tmp_path, outage=outage)

    await get(transport)

    assert ledger.records[0]["injected"] is False


async def test_recording_transport_records_a_transport_error_and_raises_it(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("no route", request=request)  # noqa: TRY003 - the transport error under test

    transport, ledger = recorder(handler, tmp_path)

    with pytest.raises(httpx.ConnectTimeout):
        await get(transport)

    assert ledger.records[0]["error"] == "ConnectTimeout"
    assert ledger.records[0]["injected"] is False


async def test_recording_transport_tracks_how_long_access_has_been_refused(tmp_path):
    answers = iter([401, 403, 200])
    transport, _ledger = recorder(lambda request: httpx.Response(next(answers), json=[]), tmp_path)

    assert transport.denied_since is None
    await get(transport)
    assert transport.denied_since == IN_SESSION
    await get(transport)
    assert transport.denied_since == IN_SESSION
    await get(transport)
    assert transport.denied_since is None


async def test_recording_transport_stays_usable_after_a_client_closes_it(tmp_path):
    transport, ledger = recorder(lambda request: httpx.Response(200, json=[]), tmp_path)

    await get(transport)
    await get(transport)

    assert len(ledger.records) == 2


# --- the discovery watch ------------------------------------------------------


def session_at(start: datetime, end: datetime) -> list[dict[str, Any]]:
    return [{**MONTREAL, "date_start": start.isoformat(), "date_end": end.isoformat()}]


@pytest.mark.parametrize(
    ("answer", "outcome"),
    [
        (lambda request: httpx.Response(200, json=[MONTREAL]), "open"),
        (
            lambda request: httpx.Response(
                200, json=session_at(IN_SESSION + timedelta(hours=3), IN_SESSION + timedelta(hours=4))
            ),
            "upcoming",
        ),
        (
            lambda request: httpx.Response(
                200, json=session_at(IN_SESSION - timedelta(days=5), IN_SESSION - timedelta(days=4))
            ),
            "ended",
        ),
        (lambda request: httpx.Response(401, json={"detail": "Live session in progress"}), "denied"),
        (lambda request: httpx.Response(403, json={"detail": "Forbidden"}), "denied"),
        (lambda request: httpx.Response(200, json=[]), "empty"),
        (lambda request: httpx.Response(404, json={"detail": "No results found."}), "empty"),
        (lambda request: httpx.Response(500, json={"detail": "Server error"}), "error"),
        (lambda request: httpx.Response(429, json={"detail": "Too many requests"}), "rate_limited"),
        (lambda request: httpx.Response(200, json=[{"session_key": "not-a-session"}]), "error"),
    ],
)
async def test_watch_once_classifies_the_discovery_answer(build_probe, answer, outcome):
    probe = build_probe(lambda fake: answer, IN_SESSION)

    assert await watch_once(probe) == outcome

    (record,) = of_kind(probe, "watch")
    assert record["outcome"] == outcome
    assert record["ts"] == IN_SESSION.isoformat()


async def test_watch_once_reports_an_unreachable_host(build_probe):
    def answer(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("dns failure", request=request)  # noqa: TRY003 - the transport error under test

    probe = build_probe(lambda fake: answer, IN_SESSION)

    assert await watch_once(probe) == "unreachable"


async def test_watch_once_records_the_session_and_the_refusal_status(build_probe):
    probe = build_probe(lambda fake: lambda request: httpx.Response(200, json=[MONTREAL]), IN_SESSION)
    await watch_once(probe)
    refused = build_probe(lambda fake: lambda request: httpx.Response(401, json={}), IN_SESSION)
    await watch_once(refused)

    assert of_kind(probe, "watch")[0]["session_key"] == 11291
    assert of_kind(probe, "watch")[0]["session_name"] == "Race"
    assert of_kind(refused, "watch")[0]["http_status"] == 401


# --- whole runs ---------------------------------------------------------------


async def test_probe_validates_a_run_inside_the_session(build_probe, excerpt_dir):
    probe = build_probe(lambda fake: openf1_handler(excerpt_dir, fake), IN_SESSION)
    probe.ledger.add(probe_start_record(plan_args("--expect-session", "11291"), IN_SESSION, BUILD))
    deadline = IN_SESSION + timedelta(seconds=100)

    await probe_session(probe, Plan(deadline=deadline))

    assert [event["name"] for event in of_kind(probe, "event")] == ["probe_start", "run_start", "run_end"]
    assert of_kind(probe, "event")[2]["reason"] == "deadline"
    statuses = [sample["status"] for sample in of_kind(probe, "sample")]
    assert "Live · data to 20:32:29 UTC" in statuses
    data_sample = next(s for s in of_kind(probe, "sample") if s["status"] == "Live · data to 20:32:29 UTC")
    assert data_sample["table_shown"] is True
    assert data_sample["table_rows"] == 22
    assert data_sample["map_shown"] is True
    assert data_sample["map_caption"] == "Montreal · 20:32:29 UTC"
    found = verdicts(probe)
    for check_id in ("crash", "access", "discovery", "status_vocabulary", "live_data", "data_lag", "map"):
        assert found[check_id] == "pass", check_id
    # The window is the stretch of the session this run watched: the probe ran for 100 s.
    summary = analyze(probe.ledger.records, SPONSOR_LIMITS, IN_SESSION, deadline)
    assert [(c.check_id, c.verdict) for c in summary.checks if c.check_id in ("session", "coverage")] == [
        ("session", "pass"),
        ("coverage", "pass"),
    ]
    assert summary.exit_code == 0


async def test_probe_tags_app_requests_with_the_run_phase(build_probe, excerpt_dir):
    probe = build_probe(lambda fake: openf1_handler(excerpt_dir, fake), IN_SESSION)

    await probe_session(probe, Plan(deadline=IN_SESSION + timedelta(seconds=30)))

    requests = of_kind(probe, "http")
    assert requests[0]["phase"] == "watch"
    assert requests[1]["phase"] == "run-1"
    assert (requests[1]["path"], requests[1]["query"]) == ("/v1/sessions", "session_key=latest")
    assert {r["path"] for r in requests if r["phase"] == "run-1"} >= {"/v1/drivers", "/v1/position", "/v1/location"}


async def test_probe_records_only_changes_and_heartbeats(build_probe, excerpt_dir):
    probe = build_probe(lambda fake: openf1_handler(excerpt_dir, fake), IN_SESSION)

    await probe_session(probe, Plan(deadline=IN_SESSION + timedelta(seconds=120)))

    samples = of_kind(probe, "sample")
    repeats = [s for s in samples if not s["changed"]]
    assert 1 <= len(repeats) <= 4  # about 100 s of an unchanged status, one heartbeat per 30 s
    assert len(samples) < 12


async def test_probe_stops_when_the_app_reports_the_session_ended(build_probe, excerpt_dir):
    start = SESSION_END + timedelta(minutes=59, seconds=30)
    probe = build_probe(lambda fake: openf1_handler(excerpt_dir, fake), start)

    await probe_session(probe, Plan(deadline=start + timedelta(minutes=30)))

    assert of_kind(probe, "event")[-1]["reason"] == "ended"
    assert of_kind(probe, "sample")[-1]["status"] == "Live ended · data to 20:32:29 UTC"
    assert len(of_kind(probe, "watch")) == 1
    assert probe.clock() < start + timedelta(minutes=5)


async def test_probe_shows_the_app_once_when_access_is_refused_and_keeps_watching(build_probe, excerpt_dir):
    probe = build_probe(lambda fake: openf1_handler(excerpt_dir, fake, refuse_after=0), IN_SESSION)

    await probe_session(probe, Plan(deadline=IN_SESSION + timedelta(seconds=300)))

    assert [w["outcome"] for w in of_kind(probe, "watch")] == ["denied"] * len(of_kind(probe, "watch"))
    assert 4 <= len(of_kind(probe, "watch")) <= 6
    assert [e["name"] for e in of_kind(probe, "event")] == ["run_start", "run_end"]
    assert of_kind(probe, "sample")[-1]["status"] == (
        "Live unavailable — OpenF1 refused access (HTTP 401). "
        "Live data needs an OpenF1 subscription: set OPENF1_USERNAME and OPENF1_PASSWORD."
    )
    summary = analyze(probe.ledger.records, FREE_LIMITS, SESSION_START, SESSION_END)
    assert summary.exit_code == 4
    access = next(check for check in summary.checks if check.check_id == "access")
    assert "Live session in progress" in access.evidence


async def test_probe_stops_a_run_when_the_app_stops_after_refused_requests(build_probe, excerpt_dir):
    # The watch poll, the discovery, and the 8 requests of the first tick succeed; the rest are refused.
    probe = build_probe(lambda fake: openf1_handler(excerpt_dir, fake, refuse_after=10), IN_SESSION)

    await probe_session(probe, Plan(deadline=IN_SESSION + timedelta(seconds=600)))

    run_end = next(e for e in of_kind(probe, "event") if e["name"] == "run_end")
    first_refusal = next(r for r in of_kind(probe, "http") if r["status"] == 401)
    refused_for = datetime.fromisoformat(run_end["ts"]) - datetime.fromisoformat(first_refusal["ts"])
    assert run_end["reason"] == "stopped"
    assert of_kind(probe, "sample")[-1]["status"] == "Live stopped — OpenF1 refused access (HTTP 401)."
    assert refused_for.total_seconds() < DENIED_STOP_S
    assert len([e for e in of_kind(probe, "event") if e["name"] == "run_start"]) == 1


async def test_probe_runs_the_outage_drill(build_probe, excerpt_dir):
    outage = Outage(IN_SESSION + timedelta(seconds=40), IN_SESSION + timedelta(seconds=60))
    probe = build_probe(lambda fake: openf1_handler(excerpt_dir, fake), IN_SESSION, outage=outage)

    await probe_session(probe, Plan(deadline=IN_SESSION + timedelta(seconds=100)))

    names = [event["name"] for event in of_kind(probe, "event")]
    assert names == ["run_start", "outage_start", "outage_end", "run_end"]
    assert any(r["injected"] for r in of_kind(probe, "http"))
    assert verdicts(probe)["outage_drill"] == "pass"
    assert verdicts(probe)["unexplained_retry"] == "pass"


async def test_probe_rejoins_the_session_with_a_second_app_run(build_probe, excerpt_dir):
    probe = build_probe(lambda fake: openf1_handler(excerpt_dir, fake), IN_SESSION)
    plan = Plan(deadline=IN_SESSION + timedelta(seconds=80), rejoin_at=IN_SESSION + timedelta(seconds=30))

    await probe_session(probe, plan)

    events = [(event["name"], event.get("reason")) for event in of_kind(probe, "event")]
    assert events == [("run_start", None), ("run_end", "rejoin"), ("run_start", None), ("run_end", "deadline")]
    second = [r for r in of_kind(probe, "http") if r["phase"] == "run-2"]
    assert (second[0]["path"], second[0]["query"]) == ("/v1/sessions", "session_key=latest")
    rejoined = [s for s in of_kind(probe, "sample") if s["run"] == 2]
    assert any(s["status"] == "Live · data to 20:32:29 UTC" and s["table_rows"] == 22 for s in rejoined)
    assert verdicts(probe)["discovery"] == "pass"


async def test_probe_records_an_app_crash_and_bounds_the_retries(build_probe, excerpt_dir):
    def broken_factory():
        raise RuntimeError("boom")

    probe = build_probe(lambda fake: openf1_handler(excerpt_dir, fake), IN_SESSION, app_factory=broken_factory)

    await probe_session(probe, Plan(deadline=IN_SESSION + timedelta(hours=2)))

    errors = [e for e in of_kind(probe, "event") if e["name"] == "run_error"]
    assert len(errors) == MAX_RUNS
    assert errors[0]["error"] == "RuntimeError: boom"
    assert verdicts(probe)["crash"] == "fail"


async def test_probe_waits_through_an_ended_session_without_running_the_app(build_probe):
    stale = session_at(IN_SESSION - timedelta(days=5), IN_SESSION - timedelta(days=4))
    probe = build_probe(lambda fake: lambda request: httpx.Response(200, json=stale), IN_SESSION)

    await probe_session(probe, Plan(deadline=IN_SESSION + timedelta(seconds=180)))

    assert [w["outcome"] for w in of_kind(probe, "watch")] == ["ended", "ended", "ended"]
    assert of_kind(probe, "event") == []
    assert analyze(probe.ledger.records, FREE_LIMITS, None, None).exit_code == 3


async def test_probe_runs_the_app_once_at_the_start_when_asked_for_a_smoke_run(build_probe):
    stale = session_at(IN_SESSION - timedelta(days=5), IN_SESSION - timedelta(days=4))
    probe = build_probe(lambda fake: lambda request: httpx.Response(200, json=stale), IN_SESSION)

    await probe_session(probe, Plan(deadline=IN_SESSION + timedelta(seconds=150), run_first=True))

    events = [(event["name"], event.get("reason")) for event in of_kind(probe, "event")]
    assert events == [("run_start", None), ("run_end", "stopped")]
    ended_at = (IN_SESSION - timedelta(days=4)).strftime("%H:%M")
    assert of_kind(probe, "sample")[-1]["status"] == f"Live unavailable — latest session (Race) ended {ended_at} UTC."
    assert [w["outcome"] for w in of_kind(probe, "watch")] == ["ended", "ended", "ended"]
    assert analyze(probe.ledger.records, FREE_LIMITS, None, None).exit_code == 3


def test_build_plan_carries_the_smoke_run_flag():
    assert build_plan(plan_args("--run-now"), IN_SESSION).run_first is True
    assert build_plan(plan_args(), IN_SESSION).run_first is False


# --- the report and the command line -------------------------------------------


def test_write_report_writes_the_summary_and_the_markdown_report(tmp_path):
    records = [{"kind": "watch", "ts": IN_SESSION.isoformat(), "outcome": "ended", "http_status": None}]

    summary = write_report(tmp_path, records, title="Race (11291)", limits=FREE_LIMITS, window=(None, None))

    saved = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary.exit_code == 3
    assert saved["exit_code"] == 3
    assert saved["title"] == "Race (11291)"
    assert {check["check_id"] for check in saved["checks"]} >= {"access", "live_data", "data_lag"}
    assert (tmp_path / "REPORT.md").read_text(encoding="utf-8").startswith("# Live probe report — Race (11291)")


def test_write_report_shows_the_build_in_both_outputs_and_keeps_raw_values_in_the_summary(tmp_path):
    build = {"version": "0.3.0", "commit": "0123456789abcdef0123456789abcdef01234567", "dirty": True}
    records = [probe_start_record(plan_args(), IN_SESSION, build)]

    write_report(tmp_path, records, title="Race\n<b>", limits=FREE_LIMITS, window=(None, None))

    saved = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    report = (tmp_path / "REPORT.md").read_text(encoding="utf-8")
    assert saved["stats"]["build"] == build
    assert saved["title"] == "Race\n<b>"
    assert "Build: 0.3.0, commit 0123456789ab, dirty tree" in report
    assert "<b>" not in report


def test_main_analyze_skips_a_last_line_cut_by_a_kill(tmp_path, capsys):
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.add({"kind": "watch", "ts": IN_SESSION.isoformat(), "outcome": "unreachable", "http_status": None})
    with (tmp_path / "ledger.jsonl").open("a", encoding="utf-8") as file:
        file.write('{"kind": "sample", "ts"')

    code = main(["--analyze", str(tmp_path)])

    assert code == 5
    assert "not valid JSON" in capsys.readouterr().err


def test_main_analyze_rebuilds_the_report_from_a_saved_ledger(tmp_path, capsys):
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.add({"kind": "watch", "ts": IN_SESSION.isoformat(), "outcome": "unreachable", "http_status": None})

    code = main(["--analyze", str(tmp_path)])

    assert code == 5
    assert (tmp_path / "REPORT.md").exists()
    printed = json.loads(capsys.readouterr().out)
    assert printed == {"exit_code": 5, "report": str(tmp_path / "REPORT.md")}


def test_main_analyze_reports_a_missing_ledger_as_a_usage_error(tmp_path, capsys):
    code = main(["--analyze", str(tmp_path / "absent")])

    assert code == 2
    assert "ledger.jsonl" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("date_start", "date_end", "lag_verdict"),
    [
        pytest.param("not a time", "2026-05-24T21:00:00+00:00", "not_observed", id="not-a-time"),
        pytest.param("2026-05-24T19:00:00", "2026-05-24T21:00:00", "pass", id="no-utc-offset"),
    ],
)
def test_main_analyze_writes_the_report_when_openf1_gave_unusable_session_times(
    tmp_path, capsys, date_start, date_end, lag_verdict
):
    ledger = Ledger(tmp_path / "ledger.jsonl")
    session = {"session_key": 11291, "session_name": "Race", "date_start": date_start, "date_end": date_end}
    ledger.add(
        {
            "kind": "http",
            "phase": "watch",
            "ts": IN_SESSION.isoformat(),
            "method": "GET",
            "path": "/v1/sessions",
            "query": "session_key=latest",
            "status": 200,
            "session": session,
        }
    )
    head = IN_SESSION - timedelta(seconds=10)
    ledger.add(
        {
            "kind": "sample",
            "run": 1,
            "ts": IN_SESSION.isoformat(),
            "status": f"Live · data to {head:%H:%M:%S} UTC",
            "changed": True,
            "table_shown": True,
            "table_rows": 22,
            "map_shown": False,
            "map_caption": "",
        }
    )

    code = main(["--analyze", str(tmp_path)])

    assert code == 3
    saved = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    verdicts_by_id = {check["check_id"]: check["verdict"] for check in saved["checks"]}
    assert verdicts_by_id["data_lag"] == lag_verdict


def plan_args(*argv: str) -> argparse.Namespace:
    return parse_args(list(argv))


def test_build_plan_runs_until_the_app_would_report_the_session_ended():
    args = plan_args("--expect-end", "2026-05-24T21:00:00+00:00")

    plan = build_plan(args, SESSION_START - timedelta(minutes=20))

    assert plan.deadline == SESSION_END + timedelta(hours=1, minutes=5)


def test_build_plan_caps_the_run_at_the_maximum_duration():
    args = plan_args("--expect-end", "2026-05-24T21:00:00+00:00", "--max-duration", "600")

    plan = build_plan(args, IN_SESSION)

    assert plan.deadline == IN_SESSION + timedelta(seconds=600)


def test_build_plan_without_an_expected_session_uses_the_maximum_duration():
    plan = build_plan(plan_args("--max-duration", "900"), IN_SESSION)

    assert plan.deadline == IN_SESSION + timedelta(seconds=900)
    assert plan.rejoin_at is None


def test_build_plan_carries_the_rejoin_time_and_the_watch_interval():
    args = plan_args("--rejoin-at", "2026-05-24T19:25:00+00:00", "--watch-interval", "30")

    plan = build_plan(args, IN_SESSION)

    assert plan.rejoin_at == datetime(2026, 5, 24, 19, 25, tzinfo=UTC)
    assert plan.watch_interval_s == 30.0


@pytest.mark.parametrize(
    "argv",
    [
        ["--expect-end", "2026-05-24T21:00:00"],  # no UTC offset
        ["--outage-at", "2026-05-24T19:10:00+00:00"],  # an outage needs a duration
        ["--outage-for", "45"],  # a duration needs a start
        ["--max-duration", "999999"],  # above the hard cap
        ["--watch-interval", "5"],  # faster than the probe may poll
        ["--tier", "platinum"],
    ],
)
def test_parse_args_rejects_unusable_arguments(argv, capsys):
    with pytest.raises(SystemExit) as raised:
        parse_args(argv)

    assert raised.value.code == 2
    assert capsys.readouterr().err
