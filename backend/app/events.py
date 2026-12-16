"""Live execution-event fan-out for WebSockets.

Producers (API request threads, the simulator, or the separate Kafka worker process) call
`publish_event`. Inside the API process, events go straight to subscriber queues. When Redis is
configured, events are also published on a Redis channel so alerts raised by the worker process
reach browsers connected to the API.
"""
import asyncio
import json
import logging
import threading

from .infra import get_redis

log = logging.getLogger("agentos.events")
CHANNEL = "agentos:events"


class Broadcaster:
    def __init__(self):
        self._subs: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()

    def bind_loop(self, loop: asyncio.AbstractEventLoop):
        self._loop = loop

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=500)
        with self._lock:
            self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue):
        with self._lock:
            self._subs.discard(q)

    @property
    def subscriber_count(self) -> int:
        return len(self._subs)

    def _deliver(self, event: dict):
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass  # slow client; drop rather than block the pipeline

    def local_publish(self, event: dict):
        """Thread-safe delivery to this process's subscribers."""
        loop = self._loop
        if loop is None or loop.is_closed():
            self._deliver(event)
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            self._deliver(event)
        else:
            loop.call_soon_threadsafe(self._deliver, event)


broadcaster = Broadcaster()


def publish_event(event: dict, from_worker: bool = False):
    r = get_redis()
    if r is not None:
        try:
            r.publish(CHANNEL, json.dumps(event, default=str))
            return  # API's redis listener delivers it locally (avoids duplicates)
        except Exception as e:  # pragma: no cover
            log.warning("redis publish failed: %s", e)
    if not from_worker:
        broadcaster.local_publish(event)


async def redis_listener():  # pragma: no cover - requires redis
    r = get_redis()
    if r is None:
        return
    pubsub = r.pubsub()
    pubsub.subscribe(CHANNEL)
    loop = asyncio.get_running_loop()
    while True:
        msg = await loop.run_in_executor(None, lambda: pubsub.get_message(timeout=1.0))
        if msg and msg.get("type") == "message":
            try:
                broadcaster.local_publish(json.loads(msg["data"]))
            except Exception:
                log.exception("bad event")
