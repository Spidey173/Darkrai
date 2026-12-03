import asyncio
import json
import logging
import uuid
from collections import deque
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional
from starlette.websockets import WebSocket, WebSocketState

try:
    import redis.asyncio as aioredis
except ImportError:
    aioredis = None

from backend.app.core.config import settings
from backend.app.core.logging import sanitize_url

logger = logging.getLogger("app.services.event_stream")


class EventStreamBroker:
    """
    Central real-time Pub/Sub broker for Darkrai dashboard observability.
    Supports authenticated WebSocket connections, Server-Sent Events (SSE),
    a tenant-filtered recent-event ring buffer, and an optional Redis Pub/Sub
    bridge for cross-process broadcasting between standalone workers and API instances.
    """

    PUBSUB_CHANNEL = "darkrai:stream:events"

    def __init__(self, buffer_size: int = 100):
        # Map connection -> optional user_id
        self._websockets: Dict[WebSocket, Optional[str]] = {}
        self._sse_queues: Dict[asyncio.Queue, Optional[str]] = {}
        self._recent_events: deque = deque(maxlen=buffer_size)
        self._lock = asyncio.Lock()

        # Cross-process Redis Pub/Sub state
        self._instance_id: str = uuid.uuid4().hex
        self._pub_redis: Optional[Any] = None
        self._sub_redis: Optional[Any] = None
        self._pubsub: Optional[Any] = None
        self._sub_task: Optional[asyncio.Task] = None
        self._pubsub_running: bool = False
        self._pubsub_lock = asyncio.Lock()

    async def start_pubsub(self, subscribe: bool = True) -> bool:
        """
        Starts the Redis Pub/Sub bridge for cross-process event streaming.
        - API processes call start_pubsub(subscribe=True) to both publish and forward
          worker broadcasts to connected WebSocket/SSE clients.
        - Standalone worker processes call start_pubsub(subscribe=False) to publish
          events without opening an unnecessary subscriber connection.
        """
        if not settings.USE_REDIS_QUEUE or aioredis is None:
            logger.info("Redis Pub/Sub bridge disabled (USE_REDIS_QUEUE=%s).", settings.USE_REDIS_QUEUE)
            return False

        async with self._pubsub_lock:
            if self._pubsub_running:
                return True

            try:
                pub_client = aioredis.from_url(
                    settings.REDIS_URL,
                    decode_responses=True,
                    socket_connect_timeout=2.0,
                    socket_timeout=3.0,
                )
                await pub_client.ping()
                self._pub_redis = pub_client
                self._pubsub_running = True

                if subscribe:
                    self._sub_task = asyncio.create_task(self._subscriber_loop())

                logger.info(
                    "EventStreamBroker Redis Pub/Sub started (subscribe=%s, channel=%s, url=%s).",
                    subscribe,
                    self.PUBSUB_CHANNEL,
                    sanitize_url(settings.REDIS_URL),
                )
                return True
            except Exception as exc:
                logger.warning(
                    "EventStreamBroker could not connect to Redis Pub/Sub (%s); "
                    "continuing with in-process streaming and polling fallback.",
                    exc,
                )
                self._pub_redis = None
                self._pubsub_running = False
                return False

    async def stop_pubsub(self) -> None:
        """Gracefully shuts down Redis Pub/Sub subscriber loop and closes Redis clients."""
        async with self._pubsub_lock:
            self._pubsub_running = False

            if self._sub_task:
                self._sub_task.cancel()
                try:
                    await self._sub_task
                except asyncio.CancelledError:
                    pass
                self._sub_task = None

            await self._close_subscriber_handles()

            if self._pub_redis is not None:
                try:
                    if hasattr(self._pub_redis, "aclose"):
                        await self._pub_redis.aclose()
                    else:
                        await self._pub_redis.close()
                except Exception:
                    pass
                self._pub_redis = None

            logger.info("EventStreamBroker Redis Pub/Sub stopped.")

    async def _close_subscriber_handles(self) -> None:
        if self._pubsub is not None:
            try:
                await self._pubsub.unsubscribe(self.PUBSUB_CHANNEL)
            except Exception:
                pass
            try:
                if hasattr(self._pubsub, "aclose"):
                    await self._pubsub.aclose()
                else:
                    await self._pubsub.close()
            except Exception:
                pass
            self._pubsub = None

        if self._sub_redis is not None:
            try:
                if hasattr(self._sub_redis, "aclose"):
                    await self._sub_redis.aclose()
                else:
                    await self._sub_redis.close()
            except Exception:
                pass
            self._sub_redis = None

    async def _subscriber_loop(self) -> None:
        """Listens on Redis Pub/Sub and forwards remote process events to local clients."""
        backoff = 1.0
        while self._pubsub_running:
            try:
                self._sub_redis = aioredis.from_url(
                    settings.REDIS_URL,
                    decode_responses=True,
                    socket_connect_timeout=2.0,
                )
                self._pubsub = self._sub_redis.pubsub()
                await self._pubsub.subscribe(self.PUBSUB_CHANNEL)
                backoff = 1.0

                while self._pubsub_running:
                    raw_msg = await self._pubsub.get_message(
                        ignore_subscribe_messages=True, timeout=1.0
                    )
                    if not raw_msg:
                        await asyncio.sleep(0.05)
                        continue
                    data = raw_msg.get("data")
                    if isinstance(data, str):
                        await self._handle_pubsub_payload(data)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning(
                    "EventStreamBroker Redis Pub/Sub subscriber error (%s); reconnecting in %.1fs.",
                    exc,
                    backoff,
                )
                await self._close_subscriber_handles()
                try:
                    await asyncio.sleep(backoff)
                except asyncio.CancelledError:
                    break
                backoff = min(backoff * 2.0, 30.0)

        await self._close_subscriber_handles()

    async def _handle_pubsub_payload(self, raw_payload: str) -> bool:
        """
        Parses a Redis Pub/Sub envelope and dispatches it locally unless it originated
        from this exact broker instance (preventing duplicate delivery).
        """
        try:
            envelope = json.loads(raw_payload)
        except Exception:
            logger.debug("Ignoring malformed Pub/Sub payload.")
            return False

        if not isinstance(envelope, dict):
            return False

        if envelope.get("origin") == self._instance_id:
            return False

        message = envelope.get("message")
        if not isinstance(message, dict) or "type" not in message:
            return False

        await self._dispatch_local(message)
        return True

    async def register_websocket(self, websocket: WebSocket, user_id: Optional[str] = None) -> None:
        """Registers a new active WebSocket connection and transmits user-scoped event history."""
        str_user_id = str(user_id) if user_id else None
        async with self._lock:
            self._websockets[websocket] = str_user_id
            logger.info("WebSocket client registered (user: %s). Active clients: %d", str_user_id, len(self._websockets))
            history = [
                e for e in self._recent_events
                if e.get("user_id") is None or str_user_id is None or e.get("user_id") == str_user_id
            ]

        for event in history:
            try:
                await websocket.send_text(json.dumps(event))
            except Exception:
                break

    async def unregister_websocket(self, websocket: WebSocket) -> None:
        """Removes a disconnected WebSocket connection."""
        async with self._lock:
            self._websockets.pop(websocket, None)
            logger.info("WebSocket client disconnected. Active clients: %d", len(self._websockets))

    async def register_sse_subscriber(self, user_id: Optional[str] = None) -> asyncio.Queue:
        """Registers a new SSE listener queue and feeds user-scoped history."""
        str_user_id = str(user_id) if user_id else None
        queue: asyncio.Queue = asyncio.Queue(maxsize=200)
        async with self._lock:
            self._sse_queues[queue] = str_user_id
            history = [
                e for e in self._recent_events
                if e.get("user_id") is None or str_user_id is None or e.get("user_id") == str_user_id
            ]

        for event in history:
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass
        return queue

    async def unregister_sse_subscriber(self, queue: asyncio.Queue) -> None:
        """Removes an active SSE listener queue."""
        async with self._lock:
            self._sse_queues.pop(queue, None)

    async def _dispatch_local(self, message: Dict[str, Any]) -> None:
        """Delivers a formatted event message to local WebSocket/SSE clients and ring buffer."""
        str_user_id = message.get("user_id")
        async with self._lock:
            self._recent_events.append(message)
            dead_websockets = []
            for ws, ws_user_id in list(self._websockets.items()):
                if str_user_id is not None and ws_user_id is not None and ws_user_id != str_user_id:
                    continue
                try:
                    if ws.client_state == WebSocketState.CONNECTED:
                        await ws.send_text(json.dumps(message))
                    else:
                        dead_websockets.append(ws)
                except Exception as err:
                    logger.debug("Failed sending to WebSocket client: %s", err)
                    dead_websockets.append(ws)
            for ws in dead_websockets:
                self._websockets.pop(ws, None)

            dead_sse = []
            for q, sse_user_id in list(self._sse_queues.items()):
                if str_user_id is not None and sse_user_id is not None and sse_user_id != str_user_id:
                    continue
                try:
                    q.put_nowait(message)
                except asyncio.QueueFull:
                    try:
                        q.get_nowait()
                        q.put_nowait(message)
                    except Exception:
                        dead_sse.append(q)
            for q in dead_sse:
                self._sse_queues.pop(q, None)

    async def broadcast(
        self,
        event_type: str,
        data: Dict[str, Any],
        level: str = "INFO",
        user_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Broadcasts an event to authorized local WebSocket/SSE clients and publishes to
        Redis Pub/Sub (when active) so separate API/worker containers stay synchronized.
        """
        str_user_id = str(user_id) if user_id else None
        message = {
            "type": event_type,
            "level": level,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": data,
            "user_id": str_user_id
        }

        await self._dispatch_local(message)

        if self._pub_redis is not None:
            envelope = json.dumps({"origin": self._instance_id, "message": message})
            try:
                await self._pub_redis.publish(self.PUBSUB_CHANNEL, envelope)
            except Exception as exc:
                logger.warning("Redis Pub/Sub publish failed (%s); local delivery succeeded.", exc)

        return message

    def get_recent_events(self, user_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Returns snapshot of recent broadcast events, filtered by user tenant if specified."""
        str_user_id = str(user_id) if user_id else None
        if str_user_id is None:
            return list(self._recent_events)
        return [
            e for e in self._recent_events
            if e.get("user_id") is None or e.get("user_id") == str_user_id
        ]

    @property
    def subscriber_count(self) -> int:
        return len(self._websockets) + len(self._sse_queues)


# Global singleton instance
stream_broker = EventStreamBroker()
