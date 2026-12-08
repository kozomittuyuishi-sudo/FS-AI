"""
streaming/manager.py
FSAI StreamManager — lifecycle owner of the streaming subsystem.

Responsibilities
----------------
- Register data sources (anything implementing BaseSource).
- Start / stop all registered sources.
- Receive normalized FSAIEvents from sources.
- Forward every event to the EventBus.

The StreamManager is NOT responsible for:
- RAG, Brain reasoning, Message Parsing, Agent Acts, Vision, Dashboard.

It runs an asyncio event loop in a dedicated background thread so that
the synchronous main.py loop (frontend.wait()) is never blocked.

Lifecycle
---------
    manager = StreamManager()
    manager.register_source(my_source)
    manager.start()          # starts background thread + asyncio loop
    ...
    manager.stop()           # signals loop to stop, joins thread

Sources emit events by calling manager.ingest(event).  That call is safe
from any thread.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import List

from streaming.bus import EventBus
from streaming.event import FSAIEvent

log = logging.getLogger("fsai.stream.manager")


class BaseSource:
    """
    Minimal interface every data source must implement.

    Subclass this and override:
    - name       (property) — unique string identifier
    - start(manager) — begin producing events; call manager.ingest(event)
    - stop()           — stop producing, clean up
    """

    @property
    def name(self) -> str:
        raise NotImplementedError

    async def start(self, manager: "StreamManager") -> None:
        raise NotImplementedError

    async def stop(self) -> None:
        raise NotImplementedError


class StreamManager:
    """
    Central hub of the FSAI streaming layer.

    Sources push FSAIEvents to it; it forwards them to the EventBus.
    Runs in a dedicated background thread with its own asyncio event loop.
    """

    def __init__(self, bus: EventBus | None = None) -> None:
        self._bus      : EventBus               = bus or EventBus()
        self._sources  : List[BaseSource]       = []
        self._loop     : asyncio.AbstractEventLoop | None = None
        self._thread   : threading.Thread | None          = None
        self._running  : bool                             = False
        self._stop_event: asyncio.Event | None            = None

    # ------------------------------------------------------------------
    # Public API — safe to call from the main thread
    # ------------------------------------------------------------------

    @property
    def bus(self) -> EventBus:
        """Direct access to the EventBus (for subscribing from main thread)."""
        return self._bus

    @property
    def is_running(self) -> bool:
        return self._running

    def register_source(self, source: BaseSource) -> None:
        """Register a data source before start() is called."""
        if self._running:
            log.warning("[STREAM] Cannot register source after start(): %s", source.name)
            return
        self._sources.append(source)
        log.info("[STREAM] Source registered: %s", source.name)

    def ingest(self, event: FSAIEvent) -> None:
        """
        Thread-safe entry point for sources to push a normalized event.

        Sources call this from inside their async start() method — which
        already runs on the background loop — so asyncio.run_coroutine_threadsafe
        is the correct mechanism when calling from outside.
        """
        if self._loop is None or not self._running:
            log.warning("[STREAM] ingest() called but manager is not running; dropping event %s", event.event_id[:8])
            return
        asyncio.run_coroutine_threadsafe(self._dispatch(event), self._loop)

    def start(self) -> None:
        """Start the background thread and the asyncio event loop."""
        if self._running:
            log.warning("[STREAM] StreamManager already running.")
            return

        log.info("[STREAM] Starting stream manager")
        self._running = True
        self._thread = threading.Thread(
            target=self._run_loop,
            name="fsai-stream",
            daemon=True,          # exits when the main process exits
        )
        self._thread.start()

    def stop(self) -> None:
        """Signal all sources to stop and shut down the event loop cleanly."""
        if not self._running:
            return

        log.info("[STREAM] Stopping stream manager...")
        self._running = False

        if self._loop and self._stop_event:
            # Signal the loop to exit from the main thread
            self._loop.call_soon_threadsafe(self._stop_event.set)

        if self._thread:
            self._thread.join(timeout=10)
            if self._thread.is_alive():
                log.warning("[STREAM] Stream thread did not stop in time.")

        log.info("[STREAM] Stream manager stopped.")

    # ------------------------------------------------------------------
    # Internal — runs inside the background thread
    # ------------------------------------------------------------------

    def _run_loop(self) -> None:
        """Entry point for the background thread: creates and runs the event loop."""
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._main())
        except Exception as exc:
            log.error("[STREAM] Unhandled exception in stream loop: %s", exc, exc_info=True)
        finally:
            self._loop.close()
            self._loop = None
            log.debug("[STREAM] Event loop closed.")

    async def _main(self) -> None:
        """Async entry point: starts all sources, waits for stop signal."""
        self._stop_event = asyncio.Event()

        # Start all sources concurrently
        source_tasks: list[asyncio.Task] = []
        for source in self._sources:
            log.info("[STREAM] Starting source: %s", source.name)
            task = asyncio.create_task(
                self._run_source(source),
                name=f"source-{source.name}",
            )
            source_tasks.append(task)

        # Block until stop() is called from the main thread
        await self._stop_event.wait()

        # Stop every source
        for source in self._sources:
            try:
                await source.stop()
            except Exception as exc:
                log.error("[STREAM] Error stopping source %s: %s", source.name, exc, exc_info=True)

        # Cancel any still-running source tasks
        for task in source_tasks:
            if not task.done():
                task.cancel()

        # Allow cancellations to propagate
        if source_tasks:
            await asyncio.gather(*source_tasks, return_exceptions=True)

    async def _run_source(self, source: BaseSource) -> None:
        """Wrap a source's start() with error isolation."""
        try:
            await source.start(self)
        except asyncio.CancelledError:
            log.debug("[STREAM] Source %s cancelled.", source.name)
        except Exception as exc:
            log.error(
                "[STREAM] Source %s raised an exception: %s",
                source.name, exc,
                exc_info=True,
            )

    async def _dispatch(self, event: FSAIEvent) -> None:
        """Receive an event and forward it to the bus."""
        log.info("[STREAM] Event received: %s  type=%s  source=%s",
                 event.event_id[:8], event.event_type, event.source)
        await self._bus.publish(event)
        log.debug("[STREAM] Event published: %s", event.event_type)
