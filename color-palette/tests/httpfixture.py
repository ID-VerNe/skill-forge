"""Shared HTTP harness for the picker tests.

PickerServer is threaded, so ``handle_request()`` hands the connection to a
worker and returns immediately. Tests used to start that call in a thread and
``join`` it to mean "the request has been served"; with threads the join returns
before the worker finishes, and the teardown could close the store while a
response was still being written. ``serving()`` drives a real accept loop
instead and stops it deterministically.
"""

from __future__ import annotations

import contextlib
import threading
import time
from typing import Any, Callable, Iterator


def wait_for(predicate: Callable[[], bool], timeout: float = 2.0,
             interval: float = 0.02) -> bool:
    """Poll ``predicate`` until it holds, and return its final value.

    The server flags shutdown *after* it has written the response, so a client
    that has its 200 back may still observe ``pending_shutdown is False`` for a
    few hundred microseconds. Asserting on it directly is a race.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


@contextlib.contextmanager
def serving(server: Any, *cleanups: Callable[[], None]) -> Iterator[Any]:
    """Run ``server``'s accept loop in the background while the block runs.

    ``cleanups`` execute after the loop has stopped, in order. They run even if
    the block raises, so a failed assertion cannot leave a SQLite handle open on
    a temporary directory that Windows then refuses to delete.
    """
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        # Stopping the accept loop leaves workers running; drain them before the
        # cleanups below close a store they may still be querying.
        server.drain(5.0)
        thread.join(timeout=5)
        for cleanup in cleanups:
            cleanup()
