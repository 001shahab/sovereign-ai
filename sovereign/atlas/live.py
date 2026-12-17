"""In-process pub/sub that powers the Atlas live view (Server-Sent Events).

For multi-replica deployments swap this for Redis pub/sub or Postgres
LISTEN/NOTIFY — the interface (`publish` / `subscribe`) stays the same.
"""

from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator


class Broadcaster:
    def __init__(self, max_queue: int = 200) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._max_queue = max_queue

    def publish(self, event: dict[str, Any]) -> None:
        """Fan out an event. Must be called from the event-loop thread."""
        for queue in list(self._subscribers):
            if queue.full():
                try:
                    queue.get_nowait()  # drop the oldest event for slow clients
                except asyncio.QueueEmpty:
                    pass
            queue.put_nowait(event)

    async def subscribe(self) -> AsyncIterator[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(self._max_queue)
        self._subscribers.add(queue)
        try:
            while True:
                yield await queue.get()
        finally:
            self._subscribers.discard(queue)

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)


broadcaster = Broadcaster()
