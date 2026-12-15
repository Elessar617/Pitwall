"""The event loop of a job program: a blocked name lookup holds neither the run nor the exit of the program.

asyncio runs each name lookup in the default executor of the loop. The standard executor makes the loop wait for its
threads when the loop closes (up to 300 s), and the exit of the program joins them with no time limit. A job program
has a time limit, so this module gives the loop an executor with daemon threads. A job program runs under `python -I`,
so this module imports the standard library only.
"""

import asyncio
import concurrent.futures
import threading
from collections.abc import Callable, Coroutine
from typing import Any


class DaemonExecutor(concurrent.futures.ThreadPoolExecutor):
    """An executor that runs each call in its own daemon thread and keeps no pool.

    Bound: one thread for each call. A season read makes at most 4 lookups, and a recorder run makes at most one for
    each connection. A blocked lookup keeps its thread until the resolver stops it, and nothing waits for that thread.
    The pool has no thread, so `shutdown` waits for nothing.
    """

    def submit[**P, T](self, fn: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> concurrent.futures.Future[T]:
        future: concurrent.futures.Future[T] = concurrent.futures.Future()
        # A new future is pending, so this call returns True. A running future cannot be cancelled, so the thread
        # below always finds it in a state that accepts a result.
        future.set_running_or_notify_cancel()

        def work() -> None:
            try:
                future.set_result(fn(*args, **kwargs))
            except BaseException as exc:  # the future carries the error to the waiting coroutine
                future.set_exception(exc)

        threading.Thread(target=work, daemon=True).start()
        return future


def run[T](main: Coroutine[Any, Any, T]) -> T:
    """Run the coroutine to its end, as `asyncio.run` does, with a DaemonExecutor as the default executor."""
    with asyncio.Runner() as runner:
        runner.get_loop().set_default_executor(DaemonExecutor())
        return runner.run(main)
