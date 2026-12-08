"""
streaming/sources/test_source.py
TEST ONLY — NOT a real data source.

TestStreamSource periodically generates simple numbered events to prove
that the end-to-end pipeline works:

    TestStreamSource
        ↓  manager.ingest(event)
    StreamManager
        ↓  bus.publish(event)
    EventBus
        ↓
    any subscriber

Do NOT rely on this source in production code.
It exists solely to validate the streaming foundation.
"""

from __future__ import annotations

import asyncio
import logging

from streaming.event import FSAIEvent, EventType
from streaming.manager import BaseSource

log = logging.getLogger("fsai.stream.source.test")


class TestStreamSource(BaseSource):
    """
    Emits a fixed number of test events at a configurable interval.

    Parameters
    ----------
    count    : Total events to emit (default 5; use 0 for unlimited).
    interval : Seconds between events (default 1.0).
    """

    def __init__(self, count: int = 5, interval: float = 1.0) -> None:
        self._count    = count
        self._interval = interval
        self._running  = False

    @property
    def name(self) -> str:
        return "test_source"

    async def start(self, manager) -> None:
        """Produce events and push them through the manager."""
        self._running = True
        emitted = 0

        log.info("[TEST SOURCE] Starting — will emit %s event(s) every %.1fs",
                 self._count if self._count > 0 else "∞", self._interval)

        while self._running:
            if self._count > 0 and emitted >= self._count:
                log.info("[TEST SOURCE] Reached emit limit (%d). Stopping.", self._count)
                break

            emitted += 1
            event = FSAIEvent(
                event_type=EventType.TEST,
                source=self.name,
                payload=f"test event {emitted:03d}",
                metadata={"sequence": emitted},
            )

            log.info("[TEST SOURCE] Emitting: %s", event.payload)
            manager.ingest(event)

            try:
                await asyncio.sleep(self._interval)
            except asyncio.CancelledError:
                log.debug("[TEST SOURCE] Cancelled during sleep.")
                break

        self._running = False

    async def stop(self) -> None:
        """Signal the source loop to exit."""
        self._running = False
        log.info("[TEST SOURCE] Stopped.")
