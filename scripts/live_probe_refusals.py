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
# The path of the client login request, POST https://api.openf1.org/token.
LOGIN_PATH = "/token"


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


def _token_requests(http_records: Sequence[Record]) -> dict[object, list[int]]:
    """Per phase, the ascending indexes of the requests on a token path, with any status."""
    tokens: dict[object, list[int]] = {}
    for index, record in enumerate(http_records):
        if is_token_path(str(record.get("path", ""))):
            tokens.setdefault(record.get("phase"), []).append(index)
    return tokens


def _is_login(record: Record) -> bool:
    return record.get("method") == "POST" and record.get("path") == LOGIN_PATH and record.get("status") == 200


def _is_renewed(
    index: int,
    http_records: Sequence[Record],
    following: dict[int, int],
    tokens: dict[object, list[int]],
) -> bool:
    """True when the chain of the 401 at `index` is: login, any 429 of the same request, a good answer."""
    record = http_records[index]
    if record["status"] != 401 or is_token_path(str(record.get("path", ""))):
        return False
    phase_tokens = tokens.get(record.get("phase"), [])
    spot = bisect_right(phase_tokens, index)
    second = following.get(index)
    if spot == len(phase_tokens) or second is None or phase_tokens[spot] > second:
        return False
    if not _is_login(http_records[phase_tokens[spot]]):
        return False
    next_token = phase_tokens[spot + 1] if spot + 1 < len(phase_tokens) else len(http_records)
    # Each step moves to a later record of the same request, so the walk ends after
    # at most one step for each 429 answer of that request.
    while second is not None and second < next_token and http_records[second].get("status") == 429:
        second = following.get(second)
    return second is not None and second < next_token and http_records[second].get("status") in (200, 404)


def split_denials(records: Sequence[Record]) -> tuple[list[Record], list[Record]]:
    """Split the HTTP 401 and 403 answers into (refusals, renewed 401 answers), both in time order.

    A 401 is renewed when the next request of its chain is the login (POST on LOGIN_PATH with
    HTTP 200), and the next one after that, with any 429 answer of the same request skipped,
    is the same request with HTTP 200 or 404. The chain holds the later records of the same
    phase that have a token path or the same method, path, and query. No time limit applies
    between the login and the second try, because a good answer after a good login shows
    that access works and the pacer can hold a request for many seconds.
    """
    http_records = sorted((r for r in records if r.get("kind") == "http"), key=_when)
    following = _next_same_request(http_records)
    tokens = _token_requests(http_records)
    refusals: list[Record] = []
    renewed: list[Record] = []
    for index, record in enumerate(http_records):
        if record.get("status") not in DENIED_STATUSES:
            continue
        (renewed if _is_renewed(index, http_records, following, tokens) else refusals).append(record)
    return refusals, renewed


def failures_by_phase(
    requests: Sequence[Record], renewed: Sequence[Record]
) -> dict[object, tuple[list[datetime], list[Record]]]:
    """Per phase, the end times and the failed requests, both in order of end time.

    A request failed when its status is not 200 and not 404 and it is not a renewed 401.
    A request ends at its send time plus its elapsed time, or at its send time with no answer.
    """
    renewed_ids = {id(r) for r in renewed}
    ended: dict[object, list[tuple[datetime, Record]]] = {}
    for r in requests:
        if r.get("status") in (200, 404) or id(r) in renewed_ids:
            continue
        end = _when(r) + timedelta(milliseconds=r.get("elapsed_ms") or 0)
        ended.setdefault(r.get("phase"), []).append((end, r))
    result: dict[object, tuple[list[datetime], list[Record]]] = {}
    for phase, pairs in ended.items():
        pairs.sort(key=lambda pair: pair[0])
        result[phase] = ([end for end, _ in pairs], [r for _, r in pairs])
    return result
