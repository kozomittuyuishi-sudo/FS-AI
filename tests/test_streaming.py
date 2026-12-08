"""
tests/test_streaming.py
Unit tests for the FSAI streaming foundation.

Coverage
--------
 1.  Event creation
 2.  Event validation / basic structure
 3.  EventBus: subscribe
 4.  EventBus: publish (sync handler)
 5.  EventBus: publish (async handler)
 6.  EventBus: unsubscribe
 7.  EventBus: multiple subscribers
 8.  EventBus: subscriber failure isolation
 9.  EventBus: wildcard subscription
10.  StreamManager: lifecycle (start / stop)
11.  StreamManager: register source
12.  TestStreamSource: produces events end-to-end
13.  Clean shutdown (no orphan tasks)

Run from D:\\FSAI:
    .venv\\Scripts\\python.exe -m pytest tests/test_streaming.py -v
  or without pytest:
    .venv\\Scripts\\python.exe tests/test_streaming.py
"""

from __future__ import annotations

import asyncio
import threading
import time
import unittest
from typing import List
from unittest.mock import MagicMock

# Make sure we can import from the project root
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from streaming.event import FSAIEvent, EventType
from streaming.bus import EventBus, WILDCARD
from streaming.manager import StreamManager, BaseSource
from streaming.sources.test_source import TestStreamSource


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_event(event_type: str = EventType.TEST, source: str = "test") -> FSAIEvent:
    return FSAIEvent(event_type=event_type, source=source, payload="hello")


def _run_coro(coro):
    """Run a coroutine synchronously (for test convenience)."""
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# 1–2. FSAIEvent
# ---------------------------------------------------------------------------

class TestFSAIEvent(unittest.TestCase):

    def test_event_creation_defaults(self):
        """Event fields are populated with sensible defaults."""
        event = FSAIEvent(event_type="test", source="unit", payload="data")

        self.assertEqual(event.event_type, "test")
        self.assertEqual(event.source, "unit")
        self.assertEqual(event.payload, "data")
        self.assertIsNotNone(event.event_id)
        self.assertIsNotNone(event.timestamp)
        self.assertIsInstance(event.metadata, dict)

    def test_event_id_is_unique(self):
        """Each event gets a unique ID."""
        ids = {FSAIEvent(event_type="t", source="s", payload=None).event_id for _ in range(50)}
        self.assertEqual(len(ids), 50)

    def test_event_to_dict(self):
        """to_dict() includes all required fields."""
        event = FSAIEvent(event_type="api.response", source="openai", payload={"answer": 42})
        d = event.to_dict()

        for key in ("event_id", "event_type", "source", "timestamp", "payload", "metadata"):
            self.assertIn(key, d)

    def test_event_custom_metadata(self):
        """Metadata dict is stored as-is."""
        meta = {"seq": 1, "priority": "high"}
        event = FSAIEvent(event_type="message", source="chat", payload="hi", metadata=meta)
        self.assertEqual(event.metadata["seq"], 1)
        self.assertEqual(event.metadata["priority"], "high")

    def test_event_repr(self):
        """__repr__ is readable and does not crash."""
        event = _make_event()
        r = repr(event)
        self.assertIn("FSAIEvent", r)
        self.assertIn("test", r)

    def test_event_type_constants(self):
        """EventType constants exist and are non-empty strings."""
        for attr in ("TEST", "SYSTEM", "HEARTBEAT", "MESSAGE", "FILE",
                     "API_RESPONSE", "IMAGE", "AUDIO", "AGENT"):
            value = getattr(EventType, attr)
            self.assertIsInstance(value, str)
            self.assertTrue(value)


# ---------------------------------------------------------------------------
# 3–9. EventBus
# ---------------------------------------------------------------------------

class TestEventBus(unittest.TestCase):

    def setUp(self):
        self.bus = EventBus()

    # 3. subscribe
    def test_subscribe_registers_handler(self):
        handler = MagicMock()
        self.bus.subscribe("test", handler)
        self.assertEqual(self.bus.subscriber_count("test"), 1)

    def test_subscribe_idempotent(self):
        """Subscribing the same handler twice has no effect."""
        handler = MagicMock()
        self.bus.subscribe("test", handler)
        self.bus.subscribe("test", handler)
        self.assertEqual(self.bus.subscriber_count("test"), 1)

    # 4. publish — sync handler
    def test_publish_calls_sync_handler(self):
        received: List[FSAIEvent] = []

        def handler(e: FSAIEvent):
            received.append(e)

        self.bus.subscribe(EventType.TEST, handler)
        event = _make_event()
        _run_coro(self.bus.publish(event))

        self.assertEqual(len(received), 1)
        self.assertIs(received[0], event)

    # 5. publish — async handler
    def test_publish_calls_async_handler(self):
        received: List[FSAIEvent] = []

        async def async_handler(e: FSAIEvent):
            received.append(e)

        self.bus.subscribe(EventType.TEST, async_handler)
        event = _make_event()
        _run_coro(self.bus.publish(event))

        self.assertEqual(len(received), 1)
        self.assertIs(received[0], event)

    # 6. unsubscribe
    def test_unsubscribe_removes_handler(self):
        handler = MagicMock()
        self.bus.subscribe("test", handler)
        self.bus.unsubscribe("test", handler)

        _run_coro(self.bus.publish(_make_event()))
        handler.assert_not_called()

    def test_unsubscribe_nonexistent_is_safe(self):
        """Unsubscribing a handler that was never registered does not crash."""
        handler = MagicMock()
        self.bus.unsubscribe("test", handler)  # should not raise

    # 7. multiple subscribers
    def test_multiple_subscribers_all_receive(self):
        calls: List[str] = []

        def h1(e): calls.append("h1")
        def h2(e): calls.append("h2")
        def h3(e): calls.append("h3")

        for h in (h1, h2, h3):
            self.bus.subscribe(EventType.TEST, h)

        _run_coro(self.bus.publish(_make_event()))

        self.assertIn("h1", calls)
        self.assertIn("h2", calls)
        self.assertIn("h3", calls)
        self.assertEqual(len(calls), 3)

    # 8. subscriber failure isolation
    def test_subscriber_failure_does_not_crash_bus(self):
        good_received: List[FSAIEvent] = []

        def bad_handler(e):
            raise RuntimeError("Intentional subscriber crash")

        def good_handler(e):
            good_received.append(e)

        self.bus.subscribe(EventType.TEST, bad_handler)
        self.bus.subscribe(EventType.TEST, good_handler)

        # Should not raise
        _run_coro(self.bus.publish(_make_event()))

        # good_handler still received the event
        self.assertEqual(len(good_received), 1)

    # 9. wildcard
    def test_wildcard_receives_all_types(self):
        wildcard_received: List[FSAIEvent] = []

        def catch_all(e):
            wildcard_received.append(e)

        self.bus.subscribe(WILDCARD, catch_all)

        _run_coro(self.bus.publish(FSAIEvent(event_type="message", source="s", payload="x")))
        _run_coro(self.bus.publish(FSAIEvent(event_type="image",   source="s", payload="y")))
        _run_coro(self.bus.publish(FSAIEvent(event_type="audio",   source="s", payload="z")))

        self.assertEqual(len(wildcard_received), 3)

    def test_wildcard_no_duplicate_delivery(self):
        """A handler subscribed to both wildcard and specific type receives only once."""
        received: List[FSAIEvent] = []

        def handler(e):
            received.append(e)

        self.bus.subscribe(EventType.TEST, handler)
        self.bus.subscribe(WILDCARD, handler)

        _run_coro(self.bus.publish(_make_event()))
        self.assertEqual(len(received), 1)


# ---------------------------------------------------------------------------
# 10–11. StreamManager
# ---------------------------------------------------------------------------

class TestStreamManager(unittest.TestCase):

    def test_lifecycle_start_stop(self):
        """Manager starts and stops without errors."""
        manager = StreamManager()
        self.assertFalse(manager.is_running)

        manager.start()
        self.assertTrue(manager.is_running)

        time.sleep(0.1)  # let thread settle

        manager.stop()
        self.assertFalse(manager.is_running)

    def test_double_start_is_safe(self):
        """Calling start() twice does not crash or spawn duplicate threads."""
        manager = StreamManager()
        manager.start()
        manager.start()  # should log a warning and return
        manager.stop()

    def test_double_stop_is_safe(self):
        """Calling stop() twice does not crash."""
        manager = StreamManager()
        manager.start()
        manager.stop()
        manager.stop()  # second stop should be a no-op

    def test_register_source(self):
        """Registered source name is accessible after registration."""
        manager = StreamManager()
        source = TestStreamSource(count=0, interval=999)
        manager.register_source(source)
        self.assertIn(source, manager._sources)

    def test_register_after_start_is_blocked(self):
        """Registering a source after start() logs a warning and is ignored."""
        manager = StreamManager()
        manager.start()
        initial_count = len(manager._sources)
        manager.register_source(TestStreamSource(count=0))
        self.assertEqual(len(manager._sources), initial_count)
        manager.stop()

    def test_ingest_before_start_drops_event(self):
        """ingest() before start() should not crash; it logs and drops the event."""
        manager = StreamManager()
        event = _make_event()
        manager.ingest(event)  # should not raise

    def test_bus_property_returns_bus(self):
        """manager.bus returns the EventBus."""
        bus = EventBus()
        manager = StreamManager(bus=bus)
        self.assertIs(manager.bus, bus)


# ---------------------------------------------------------------------------
# 12. End-to-end: TestStreamSource → StreamManager → EventBus → subscriber
# ---------------------------------------------------------------------------

class TestEndToEnd(unittest.TestCase):

    def test_source_produces_events_through_pipeline(self):
        """
        Full pipeline test:
            TestStreamSource → manager.ingest → EventBus.publish → subscriber
        """
        received: List[FSAIEvent] = []
        lock = threading.Lock()

        def subscriber(event: FSAIEvent) -> None:
            with lock:
                received.append(event)

        bus = EventBus()
        bus.subscribe(WILDCARD, subscriber)

        manager = StreamManager(bus=bus)
        manager.register_source(TestStreamSource(count=3, interval=0.1))
        manager.start()

        # Wait long enough for all 3 events + a small buffer
        time.sleep(1.5)
        manager.stop()

        with lock:
            count = len(received)

        self.assertEqual(count, 3, f"Expected 3 events, got {count}")

        # Verify each event has the correct type and source
        for event in received:
            self.assertEqual(event.event_type, EventType.TEST)
            self.assertEqual(event.source, "test_source")
            self.assertIsInstance(event.payload, str)
            self.assertTrue(event.payload.startswith("test event"))

    def test_payload_sequence_is_ordered(self):
        """Events arrive with incrementing sequence numbers in metadata."""
        received: List[FSAIEvent] = []

        def subscriber(event: FSAIEvent) -> None:
            received.append(event)

        bus = EventBus()
        bus.subscribe(WILDCARD, subscriber)

        manager = StreamManager(bus=bus)
        manager.register_source(TestStreamSource(count=3, interval=0.05))
        manager.start()
        time.sleep(1.0)
        manager.stop()

        self.assertEqual(len(received), 3)
        sequences = [e.metadata.get("sequence") for e in received]
        self.assertEqual(sequences, [1, 2, 3])


# ---------------------------------------------------------------------------
# 13. Clean shutdown
# ---------------------------------------------------------------------------

class TestCleanShutdown(unittest.TestCase):

    def test_stop_joins_thread(self):
        """After stop(), the background thread is no longer alive."""
        # Use no registered sources — the manager loop simply waits on the
        # stop event, so the thread exits the moment stop() is called.
        manager = StreamManager()
        manager.start()

        thread = manager._thread
        self.assertIsNotNone(thread)
        time.sleep(0.1)  # let thread settle and enter the wait
        self.assertTrue(thread.is_alive())

        manager.stop()
        self.assertFalse(thread.is_alive())

    def test_source_stop_called_on_shutdown(self):
        """Source.stop() is awaited during manager.stop()."""

        stopped = threading.Event()

        class WatchedSource(BaseSource):
            @property
            def name(self): return "watched"

            async def start(self, manager):
                await asyncio.sleep(999)

            async def stop(self):
                stopped.set()

        manager = StreamManager()
        manager.register_source(WatchedSource())
        manager.start()
        time.sleep(0.2)
        manager.stop()

        self.assertTrue(stopped.is_set(), "Source.stop() was not called during shutdown")


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    unittest.main(verbosity=2)
