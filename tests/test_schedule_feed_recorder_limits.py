"""Limits of the feed recorder scheduler: the proxy setting of its client, the time limits and the job limit."""

from typing import Any

import httpx
import pytest
import schedule_feed_recorder as sched
from schedule_feed_fakes import no_real_world  # noqa: F401 - pytest finds the fixture by name

pytestmark = pytest.mark.usefixtures("no_real_world")


def test_the_schedule_fetch_builds_its_client_with_trust_env_false(monkeypatch):
    seen: list[bool] = []

    class Spy(sched.JolpicaClient):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            seen.append(self._client.trust_env)

    monkeypatch.setattr(sched, "JolpicaClient", Spy)
    transport = httpx.MockTransport(lambda request: httpx.Response(500))

    with pytest.raises(sched.ScheduleReadError):
        sched.fetch_races(2026, transport=transport)

    assert seen == [False]
