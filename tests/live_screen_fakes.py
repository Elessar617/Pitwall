"""Shared fakes for the live-screen tests: a gated sleep, two readers of a pane border and a wait loop."""

import asyncio


class WaitTimeoutError(AssertionError):
    """A wait loop ran out of pauses before its condition held."""


class SleepGate:
    """A replay sleep that blocks until the test releases it. `history` lists each requested wait."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[bool] = asyncio.Queue()
        self.history: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.history.append(seconds)
        await self.queue.get()
        self.queue.task_done()

    def release(self, count: int = 1) -> None:
        for _ in range(count):
            self.queue.put_nowait(True)


def caption_row(app, pane) -> str:
    """Return the bottom border of a pane as the terminal shows it. The caption stands there.

    Textual cuts a caption that is too long only when it draws the border, so `border_subtitle` does not show the cut.
    The compositor is the only place that holds the final cells, and Textual has no public reader for it.
    """
    region = pane.region
    return app.screen._compositor.render_strips()[region.bottom - 1].crop(region.x, region.right).text


def right_border(app, pane) -> str:
    """Return the right border of a pane as the terminal shows it, from the top row to the bottom row.

    A pane that is too far right for the terminal gives an empty text. `caption_row` tells why this reads the compositor.
    """
    region = pane.region
    strips = app.screen._compositor.render_strips()
    return "".join(strips[row].crop(region.right - 1, region.right).text for row in range(region.y, region.bottom))


def pane_rows(app, pane) -> list[str]:
    """Return each row of a pane as the terminal shows it, with the borders.

    A pane that goes below the last row of the terminal gives fewer rows, and the last one then holds the footer.
    `caption_row` tells why this reads the compositor.
    """
    region = pane.region
    strips = app.screen._compositor.render_strips()[region.y : region.bottom]
    return [strip.crop(region.x, region.right).text for strip in strips]


async def wait_until(pilot, predicate, what: str) -> None:
    for _ in range(300):
        if predicate():
            return
        await pilot.pause()
    raise WaitTimeoutError(what)
