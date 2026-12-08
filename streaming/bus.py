"""
streaming/bus.py
Lightweight internal FSAI event bus.

Responsibilities
----------------
- Accept subscriptions for specific event types (or ALL events via wildcard "*").
- Dispatch FSAIEvents to every matching subscriber.
- Isolate subscriber failures — one bad subscriber cannot crash the bus.

The bus knows NOTHING about:
- RAG, Brain reasoning, Message Parser, Agents, Vision, Dashboard.

It only distributes events to whoever has subscribed.

Thread-safety
-------------
subscribe / unsubscribe / publish may be called from the asyncio event loop
running in a background thread (see StreamManager).  A threading.Lock guards
the subscriber registry so calls from the main thread are also safe.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections import defaultdict
from typing import Callable, Coroutine, Any

from streaming.event import FSAIEvent

log = logging.getLogger("fsai.stream.bus")

# A subscriber is either a plain callable or an async coroutine function.
Subscriber = Callable[[FSAIEvent], Any]

# Wildcard: subscribe to every event regardless of type.
WILDCARD = "*"


class EventBus:
    """
    Internal FSAI event bus.

    Usage
    -----
    bus = EventBus()

    # Subscribe to a specific type:
    bus.subscribe("test", my_handler)

    # Subscribe to every event:
    bus.subscribe("*", my_catch_all)

    # Publish from inside an async context (called by StreamManager):
    await bus.publish(event)

    # Unsubscribe:
    bus.unsubscribe("test", my_handler)
    """

    def __init__(self) -> None:
        # event_type → list of subscribers
        self._subscribers: dict[str, list[Subscriber]] = defaultdict(list)
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # Subscription management
    # ------------------------------------------------------------------

    def subscribe(self, event_type: str, handler: Subscriber) -> None:
        """
        Register *handler* to receive events of *event_type*.
        Use event_type="*" to receive every event.
        """
        with self._lock:
            if handler not in self._subscribers[event_type]:
                self._subscribers[event_type].append(handler)
                log.debug("[BUS] Subscribed %s → %s",
                          getattr(handler, "__name__", repr(handler)), event_type)

    def unsubscribe(self, event_type: str, handler: Subscriber) -> None:
        """Remove *handler* from *event_type* subscriptions."""
        with self._lock:
            handlers = self._subscribers.get(event_type, [])
            if handler in handlers:
                handlers.remove(handler)
                log.debug("[BUS] Unsubscribed %s ← %s",
                          getattr(handler, "__name__", repr(handler)), event_type)

    def subscriber_count(self, event_type: str | None = None) -> int:
        """Return number of subscribers.  If event_type is None, return total."""
        with self._lock:
            if event_type is not None:
                return len(self._subscribers.get(event_type, []))
            return sum(len(v) for v in self._subscribers.values())

    # ------------------------------------------------------------------
    # Publishing
    # ------------------------------------------------------------------

    async def publish(self, event: FSAIEvent) -> None:
        """
        Deliver *event* to all matching subscribers.

        Handlers are called in subscription order.  Both sync and async
        handlers are supported.  A handler that raises is logged and skipped;
        it does NOT propagate to other subscribers or crash the bus.
        """
        with self._lock:
            # Collect handlers for this specific type + wildcard subscribers.
            targets = list(self._subscribers.get(event.event_type, []))
            targets += [
                h for h in self._subscribers.get(WILDCARD, [])
                if h not in targets
            ]

        log.debug("[BUS] Publishing %s to %d subscriber(s)", event.event_type, len(targets))

        for handler in targets:
            try:
                result = handler(event)
                # If the handler returned a coroutine, await it.
                if asyncio.iscoroutine(result):
                    await result
            except Exception as exc:
                # Subscriber failure must NOT crash the bus.
                log.error(
                    "[BUS] Subscriber %s raised an exception for event %s: %s",
                    getattr(handler, "__name__", repr(handler)),
                    event.event_id[:8],
                    exc,
                    exc_info=True,
                )
