"""
streaming/
FSAI Streaming Foundation — Objective 01.

This package provides the internal data-ingestion pipeline:

    DATA SOURCE
        ↓
    StreamManager   (streaming/manager.py)
        ↓
    FSAIEvent       (streaming/event.py)
        ↓
    EventBus        (streaming/bus.py)
        ↓
    Subscribers / Future Modules

Public surface
--------------
    from streaming import FSAIEvent, EventType
    from streaming import EventBus
    from streaming import StreamManager, BaseSource

Quick-start
-----------
    from streaming import StreamManager, EventBus, FSAIEvent, EventType
    from streaming.sources.test_source import TestStreamSource

    bus = EventBus()

    def on_event(event: FSAIEvent):
        print(event)

    bus.subscribe("*", on_event)

    manager = StreamManager(bus=bus)
    manager.register_source(TestStreamSource(count=3, interval=1.0))
    manager.start()

    import time; time.sleep(5)   # let it run

    manager.stop()

Future consumers (Brain, RAG, Parser, Agents, Vision) subscribe to the bus
and are NOT implemented here.
"""

from streaming.event import FSAIEvent, EventType
from streaming.bus import EventBus, WILDCARD
from streaming.manager import StreamManager, BaseSource

__all__ = [
    "FSAIEvent",
    "EventType",
    "EventBus",
    "WILDCARD",
    "StreamManager",
    "BaseSource",
]
