"""
main.py
FSAI entry point.

Startup order
-------------
1. Brain starts.
2. Streaming layer starts (background thread, asyncio loop).
3. Appearance (Electron/Vite) frontend starts.
4. FSAI is running.

Shutdown order (Ctrl+C or frontend exits)
------------------------------------------
1. Streaming layer stops cleanly.
2. Brain stops.
3. Frontend process is terminated.
4. FSAI stopped.
"""

import logging
import os
import subprocess
from pathlib import Path

from brain.IQ import Brain
from streaming import StreamManager, EventBus, FSAIEvent
from streaming.sources.test_source import TestStreamSource

# ---------------------------------------------------------------------------
# Logging setup — configure here so all streaming.* loggers are active.
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("fsai.main")

ROOT       = Path(__file__).resolve().parent
APPEARANCE = ROOT / "appearance"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def build_stream_manager() -> StreamManager:
    """
    Construct and configure the StreamManager.

    Subscribe a simple console listener here so integration is immediately
    visible in the terminal.  Future modules (RAG, Parser, Agents, Vision)
    will add their own subscriptions when they are implemented.
    """
    bus = EventBus()

    # Console subscriber — shows every event in the terminal.
    # This is the proof that: source → manager → event → bus → subscriber.
    def on_event(event: FSAIEvent) -> None:
        log.info(
            "[STREAM] ✓ Event received by subscriber  "
            "id=%s  type=%s  source=%s  payload=%r",
            event.event_id[:8],
            event.event_type,
            event.source,
            event.payload,
        )

    bus.subscribe("*", on_event)

    manager = StreamManager(bus=bus)

    # Register the test source (5 events, 1-second interval).
    # Replace / remove this once real sources are available.
    manager.register_source(TestStreamSource(count=5, interval=1.0))

    return manager


def start_frontend(brain: Brain) -> subprocess.Popen:
    env = os.environ.copy()
    env["FSAI_BRAIN_STATUS"] = "ONLINE" if brain.is_running() else "OFFLINE"

    return subprocess.Popen(
        ["npm.cmd", "run", "dev"],
        cwd=APPEARANCE,
        env=env,
    )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    log.info("[FSAI] Starting up...")

    # 1. Brain
    brain = Brain()
    brain.start()

    # 2. Streaming layer
    stream_manager = build_stream_manager()
    stream_manager.start()

    # 3. Appearance
    frontend = start_frontend(brain)

    log.info("[FSAI] FSAI is running.")

    try:
        frontend.wait()
    except KeyboardInterrupt:
        log.info("\n[FSAI] Stopping FSAI...")
    finally:
        # Shutdown order: streaming → brain → frontend
        stream_manager.stop()
        brain.stop()

        if frontend.poll() is None:
            frontend.terminate()

        log.info("[FSAI] FSAI stopped.")


if __name__ == "__main__":
    main()
