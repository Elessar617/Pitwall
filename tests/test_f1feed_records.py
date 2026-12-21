"""Parse one feed record: a depth limit, control-character removal and fixed error texts."""

import json
import time

import pytest
from deep_json import OPEN_LIST, OPEN_OBJECT

from pitwall.f1feed.errors import FeedDroppedError, FeedProtocolError, FeedRefusedError, FeedTooLargeError
from pitwall.f1feed.limits import MAX_DEPTH
from pitwall.f1feed.records import parse_record


def nested(levels: int) -> str:
    """Return a JSON object text with the given number of container levels, the outer object included."""
    return '{"a":' * (levels - 1) + "{}" + "}" * (levels - 1)


def test_parse_record_returns_dict_for_a_json_object():
    assert parse_record('{"type":6}') == {"type": 6}


@pytest.mark.parametrize("text", ["", "{", "not json", "[1,2]", '"text"', "7", "null", '{"a":1} x'])
def test_parse_record_rejects_bad_json_and_non_objects(text):
    with pytest.raises(FeedProtocolError):
        parse_record(text)


def test_parse_record_accepts_nesting_at_the_limit():
    assert json.dumps(parse_record(nested(MAX_DEPTH)), separators=(",", ":")) == nested(MAX_DEPTH)


def test_parse_record_accepts_lists_inside_the_limit_and_brackets_inside_strings():
    assert parse_record('{"a":[[1],"]]]}}}"],"b\\"[":"{{"}') == {"a": [[1], "]]]}}}"], 'b"[': "{{"}


def test_parse_record_rejects_nesting_over_the_limit():
    with pytest.raises(FeedProtocolError):
        parse_record(nested(MAX_DEPTH + 1))


def test_parse_record_rejects_deep_nesting_without_recursion_error():
    with pytest.raises(FeedProtocolError):
        parse_record(OPEN_LIST)
    with pytest.raises(FeedProtocolError):
        parse_record(OPEN_OBJECT)


def test_parse_record_removes_control_characters_from_keys_and_values():
    record = parse_record(json.dumps({"k\x1b[0m": ["v\x00a", {"in\x07ner": "x\x9by"}], "n": 1, "t": True}))

    assert record == {"k[0m": ["va", {"inner": "xy"}], "n": 1, "t": True}


def test_parse_record_removes_a_lone_surrogate_from_an_escape():
    record = parse_record(r'{"a\ud800b": ["x\udfffy", "\u202ez"]}')

    assert record == {"ab": ["xy", "z"]}
    record["ab"][0].encode("utf-8")


def test_parse_record_keeps_tab_and_line_feed():
    assert parse_record(json.dumps({"a\tb": "c\nd"})) == {"a\tb": "c\nd"}


HOSTILE = "https://evil.example/?id=SECRET-TOKEN-123 Authorization: Bearer abc"


def hostile_protocol_error() -> FeedProtocolError:
    with pytest.raises(FeedProtocolError) as caught:
        parse_record('{"x":"' + HOSTILE + '"')
    return caught.value


@pytest.mark.parametrize(
    "error",
    [hostile_protocol_error(), FeedRefusedError(401), FeedRefusedError(404), FeedTooLargeError(), FeedDroppedError(5)],
)
def test_feed_error_messages_hold_no_payload_url_or_token(error):
    text = str(error)

    assert text
    assert "SECRET" not in text
    assert "evil" not in text
    assert "http" not in text.lower()
    assert "Bearer" not in text


def test_feed_error_types_share_one_base_and_carry_their_numbers():
    from pitwall.f1feed.errors import FeedError

    assert all(
        issubclass(kind, FeedError)
        for kind in (FeedRefusedError, FeedProtocolError, FeedTooLargeError, FeedDroppedError)
    )
    assert FeedRefusedError(403).status == 403
    assert FeedDroppedError(5).attempts == 5
    assert "restricted" in str(FeedRefusedError(401))
    assert "restricted" in str(FeedRefusedError(403))
    assert "restricted" not in str(FeedRefusedError(404))


def test_parse_record_checks_depth_in_linear_time_on_an_unclosed_string():
    hostile = '"' + '\\"' * 32_000

    started = time.perf_counter()
    with pytest.raises(FeedProtocolError):
        parse_record(hostile)

    assert time.perf_counter() - started < 1.0
