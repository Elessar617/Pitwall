"""Request-level refusal logic of the live probe: which HTTP 401 and 403 answers are refusals.

This module reads plain request records. It does not import live_probe_checks,
so the ledger and the scheduler can use it with no cycle.
"""

from bisect import bisect_right
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

Record = dict[str, Any]

DENIED_STATUSES = (401, 403)


def _when(record: Record) -> datetime:
    return datetime.fromisoformat(record["ts"])


def is_token_path(path: str) -> bool:
    """True when a URL path has a segment equal to `token`, in any letter case."""
    return any(segment.lower() == "token" for segment in path.split("/"))


def _request_key(record: Record) -> tuple[object, object, object, object]:
    return record.get("phase"), record.get("method"), record.get("path"), record.get("query")


def _next_same_request(http_records: Sequence[Record]) -> dict[int, int]:
    """Map each index to the index of the next record with the same phase, method, path, and query."""
    later: dict[tuple[object, ...], int] = {}
    following: dict[int, int] = {}
    for index in range(len(http_records) - 1, -1, -1):
        key = _request_key(http_records[index])
        if key in later:
            following[index] = later[key]
        later[key] = index
    return following


def _token_renewals(http_records: Sequence[Record]) -> dict[object, list[int]]:
    """Per phase, the ascending indexes of the token requests that got HTTP 200."""
    renewals: dict[object, list[int]] = {}
    for index, record in enumerate(http_records):
        if is_token_path(str(record.get("path", ""))) and record.get("status") == 200:
            renewals.setdefault(record.get("phase"), []).append(index)
    return renewals


def split_denials(records: Sequence[Record]) -> tuple[list[Record], list[Record]]:
    """Split the HTTP 401 and 403 answers into (refusals, renewed 401 answers), both in time order.

    A 401 is renewed when a token request with HTTP 200 comes after it, and then the first
    later request with the same phase, method, path, and query gets HTTP 200 or 404.
    """
    http_records = sorted((r for r in records if r.get("kind") == "http"), key=_when)
    following = _next_same_request(http_records)
    renewals = _token_renewals(http_records)
    refusals: list[Record] = []
    renewed: list[Record] = []
    for index, record in enumerate(http_records):
        if record.get("status") not in DENIED_STATUSES:
            continue
        second = following.get(index)
        tokens = renewals.get(record.get("phase"), [])
        spot = bisect_right(tokens, index)
        is_renewed = (
            record["status"] == 401
            and not is_token_path(str(record.get("path", "")))
            and second is not None
            and http_records[second].get("status") in (200, 404)
            and spot < len(tokens)
            and tokens[spot] < second
        )
        (renewed if is_renewed else refusals).append(record)
    return refusals, renewed


def run_ends(requests: Sequence[Record]) -> dict[str, list[tuple[datetime, Record]]]:
    """Per phase, the requests as (end time, request) in order of end time."""
    ends: dict[str, list[tuple[datetime, Record]]] = {}
    for r in requests:
        end = _when(r) + timedelta(milliseconds=r.get("elapsed_ms") or 0)
        ends.setdefault(r["phase"], []).append((end, r))
    for pairs in ends.values():
        pairs.sort(key=lambda pair: pair[0])
    return ends
