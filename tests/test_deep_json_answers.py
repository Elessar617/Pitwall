"""A JSON answer that nests too deeply, or is not UTF-8, ends in a typed error and never in a raw one."""

import httpx
import pytest
from conftest import wrap_transport

from pitwall.api.jolpica import JolpicaClient
from pitwall.errors import DataParseError

# 200000 levels is far past the recursion limit of CPython, so json fails before it reaches the end.
DEEP = b"[" * 200000
BAD_UTF8 = b"\xff\xfe["


async def _jolpica_error_text(content: bytes) -> str:
    transport = wrap_transport(lambda request: httpx.Response(200, content=content))
    async with JolpicaClient(transport=transport) as client:
        with pytest.raises(DataParseError) as info:
            await client.get_races(season=2026)
    return str(info.value)


@pytest.mark.parametrize("body", [DEEP, BAD_UTF8], ids=["deep", "bad_utf8"])
async def test_a_jolpica_body_that_is_not_readable_json_gives_the_text_of_a_body_that_is_not_json(body):
    expected = await _jolpica_error_text(b"Not JSON content")

    assert await _jolpica_error_text(body) == expected
