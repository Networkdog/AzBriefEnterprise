"""Sharing of one asynchronous result between concurrent callers."""

from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable, Generic, Optional, TypeVar

Value = TypeVar("Value")


class SharedResult(Generic[Value]):
    """Loads a value once for everybody who needs it and keeps it for a while.

    A failed load is reported to its callers and tried again by the next one.
    """

    def __init__(self, load: Callable[[], Awaitable[Value]], ttl_s: float):
        self._load = load
        self._ttl_s = ttl_s
        self._started = 0.0
        self._task: Optional[asyncio.Future[Value]] = None

    async def get(self) -> Value:
        """Return the shared value, loading it when it is missing, old, or failed."""
        task = self._task
        if (
            task is None
            or time.monotonic() - self._started > self._ttl_s
            or (task.done() and (task.cancelled() or task.exception() is not None))
        ):
            self._started = time.monotonic()
            task = self._task = asyncio.ensure_future(self._load())
        return await asyncio.shield(task)
