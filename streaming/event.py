"""
streaming/event.py
Normalized FSAI event representation.

Every piece of data entering FSAI becomes an FSAIEvent before it touches
any downstream module (Brain, RAG, Parser, Agents, Vision, Voice, etc.).

The schema is intentionally generic — it does NOT assume messages, images,
or any particular domain. Future consumers can inspect `event_type` and
`source` to decide whether an event is relevant to them.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


# ---------------------------------------------------------------------------
# Event type constants — extend freely as new capabilities are added.
# These are conventions, not an exhaustive enum. Future modules may define
# their own prefixed types, e.g. "voice.utterance", "vision.frame", etc.
# ---------------------------------------------------------------------------

class EventType:
    # Test / internal
    TEST          = "test"
    SYSTEM        = "system"
    HEARTBEAT     = "heartbeat"

    # Data ingestion (future)
    MESSAGE       = "message"
    FILE          = "file"
    API_RESPONSE  = "api.response"
    IMAGE         = "image"
    AUDIO         = "audio"
    AGENT         = "agent"


# ---------------------------------------------------------------------------
# Core dataclass
# ---------------------------------------------------------------------------

@dataclass
class FSAIEvent:
    """
    The universal FSAI event object.

    Fields
    ------
    event_id   : Unique ID generated at creation time (UUID4 hex).
    event_type : A dot-separated string identifying the event category.
                 See EventType constants for built-in values.
    source     : Name of the data source that produced this event
                 (e.g. "test_source", "voice_mic", "api_openai").
    timestamp  : UTC creation time, ISO-8601 string.
    payload    : The actual data. Any Python object; consumers cast as needed.
    metadata   : Optional dict for source-specific extra context
                 (e.g. sequence numbers, file paths, confidence scores).
    """

    event_type : str
    source     : str
    payload    : Any
    event_id   : str                  = field(default_factory=lambda: uuid.uuid4().hex)
    timestamp  : str                  = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    metadata   : dict[str, Any]       = field(default_factory=dict)

    # ------------------------------------------------------------------
    # Convenience helpers
    # ------------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """Serialise to a plain dict (e.g. for logging or future HTTP/IPC)."""
        return {
            "event_id"   : self.event_id,
            "event_type" : self.event_type,
            "source"     : self.source,
            "timestamp"  : self.timestamp,
            "payload"    : self.payload,
            "metadata"   : self.metadata,
        }

    def __repr__(self) -> str:
        return (
            f"FSAIEvent(id={self.event_id[:8]}…, "
            f"type={self.event_type!r}, "
            f"source={self.source!r}, "
            f"ts={self.timestamp})"
        )
