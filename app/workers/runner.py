"""One event loop per worker process, reused by every async task body.

Celery is synchronous; creating a loop per task would also recreate DB pools.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Coroutine
from typing import Any

_loop: asyncio.AbstractEventLoop | None = None
_lock = threading.Lock()


def _get_loop() -> asyncio.AbstractEventLoop:
    global _loop
    with _lock:
        if _loop is None or _loop.is_closed():
            _loop = asyncio.new_event_loop()
        return _loop


def run_async[T](coro: Coroutine[Any, Any, T]) -> T:
    return _get_loop().run_until_complete(coro)
