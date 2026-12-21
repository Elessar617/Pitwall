"""A JSON answer that nests too deeply, or is not UTF-8, ends in a typed error and never in a raw one."""

import json

import httpx
import pytest
from conftest import wrap_transport
from deep_json import CLOSED_LIST, OPEN_LIST, OPEN_OBJECT

from pitwall.api.jolpica import JolpicaClient
from pitwall.errors import DataParseError

BAD_UTF8 = b"\xff\xfe["


# The precondition of each test that uses a text of deep_json. A text that the parser accepts hides a missing handler.
@pytest.mark.parametrize("text", [OPEN_LIST, OPEN_OBJECT, CLOSED_LIST], ids=["open_list", "open_object", "closed_list"])
def test_json_refuses_each_deep_text_with_a_recursion_error(text):
    with pytest.raises(RecursionError):
        json.loads(text)


async def _jolpica_error_text(content: bytes) -> str:
    transport = wrap_transport(lambda request: httpx.Response(200, content=content))
    async with JolpicaClient(transport=transport) as client:
        with pytest.raises(DataParseError) as info:
            await client.get_races(season=2026)
    return str(info.value)


@pytest.mark.parametrize("body", [OPEN_LIST.encode("ascii"), BAD_UTF8], ids=["deep", "bad_utf8"])
async def test_a_jolpica_body_that_is_not_readable_json_gives_the_text_of_a_body_that_is_not_json(body):
    expected = await _jolpica_error_text(b"Not JSON content")

    assert await _jolpica_error_text(body) == expected
