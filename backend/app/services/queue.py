import asyncio
import collections
import json
import logging
import time
import socket
import uuid
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, Optional, List, Sequence
from uuid import UUID

try:
    import redis.asyncio as aioredis
except ImportError:
    aioredis = None

from backend.app.core.config import settings
from backend.app.core.logging import sanitize_url
from backend.app.services.event_stream import stream_broker

logger = logging.getLogger("app.services.queue")

class EventQueue:
    """
    Production-grade resilient Distributed Event Queue with:
    - Explicit worker lease ownership & active lease renewal (heartbeat)
    - Concurrency-safe Transactional Outbox recovery scanner
    - Durable Redis backend with persistence checks & monitored in-memory fallback
    - Tenant-scoped DLQ management, replay APIs, queue latency, and age alerting
    """

    QUEUE_KEY = "darkrai:queue:events"
    DLQ_KEY = "darkrai:queue:dlq"
    IDEMPOTENCY_PREFIX = "darkrai:idempotency:"

    def __init__(self):
        self.worker_id: str = f"worker-{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
        self._redis: Optional[aioredis.Redis] = None
        self._is_redis_available: bool = False
        self._memory_queue: asyncio.Queue = asyncio.Queue()
        self._memory_dlq: list = []
        self._memory_idempotency: Dict[str, float] = {}  # delivery_id -> expiry timestamp
        self._worker_task: Optional[asyncio.Task] = None
        self._recovery_task: Optional[asyncio.Task] = None
        self._retry_tasks: set[asyncio.Task] = set()
        self._is_running: bool = False
        self._lock = asyncio.Lock()

        # Operational telemetry and latency monitoring
        self._latency_samples: collections.deque = collections.deque(maxlen=100)
        self.metrics = {
            "enqueued": 0,
            "processed": 0,
            "retries": 0,
            "dlq": 0,
            "recovered": 0,
            "replayed": 0,
            "failed_actions": 0,
            "backend": "initializing",
            "redis_persistence": "none"
        }

    async def connect(self) -> bool:
        """Attempts connection to Redis. Validates durability or switches to dev in-memory fallback."""
        if not settings.USE_REDIS_QUEUE or aioredis is None:
            if settings.APP_ENV == "production" and not settings.EXECUTE_INLINE:
                raise RuntimeError(
                    "Production configuration error: Redis queue is required in production (USE_REDIS_QUEUE=True) "
                    "when EXECUTE_INLINE is false. Ephemeral in-memory queues are not production-safe."
                )
            self._is_redis_available = False
            self.metrics["backend"] = "in_memory"
            logger.info("EventQueue configured for in-memory mode (worker_id=%s).", self.worker_id)
            return False

        try:
            client = aioredis.from_url(
                settings.REDIS_URL,
                decode_responses=True,
                socket_connect_timeout=2.0,
                socket_timeout=3.0
            )
            await client.ping()

            # Inspect Redis persistence configuration
            persistence_status = "active"
            try:
                info = await client.info("persistence")
                rdb_last_status = info.get("rdb_last_bgsave_status", "ok")
                aof_enabled = bool(info.get("aof_enabled", 0))
                persistence_status = f"rdb:{rdb_last_status}|aof:{aof_enabled}"
            except Exception:
                pass

            self._redis = client
            self._is_redis_available = True
            self.metrics["backend"] = "redis"
            self.metrics["redis_persistence"] = persistence_status

            safe_redis_url = sanitize_url(settings.REDIS_URL)
            logger.info("Connected to Redis at %s [Persistence: %s, worker_id=%s]", safe_redis_url, persistence_status, self.worker_id)
            await stream_broker.broadcast("queue:status", {
                "status": "connected",
                "backend": "redis",
                "persistence": persistence_status,
                "url": safe_redis_url
            })
            return True
        except Exception as exc:
            self._is_redis_available = False
            self._redis = None
            self.metrics["backend"] = "in_memory"

            if settings.APP_ENV == "production" and not settings.EXECUTE_INLINE:
                logger.critical("Production Redis connection failed: %s. In-memory queues cannot survive container restarts.", exc)
                raise RuntimeError(
                    f"Production startup failure: Cannot connect to Redis at {sanitize_url(settings.REDIS_URL)}. "
                    "A durable Redis instance is mandatory for multi-instance production deployments."
                ) from exc

            logger.warning(
                "Redis connection failed (%s). Falling back to in-memory event queue for development.",
                str(exc)
            )
            await stream_broker.broadcast("queue:status", {
                "status": "fallback",
                "backend": "in_memory",
                "reason": str(exc)
            }, level="WARNING")
            return False

    async def enqueue(self, event_id: str, delivery_id: str, payload_summary: Optional[Dict[str, Any]] = None) -> bool:
        """
        Enqueues an event payload with delivery idempotency.
        Returns True if newly enqueued, False if duplicate skipped.
        """
        if self._redis is None and not self._is_redis_available and self.metrics["backend"] == "initializing":
            await self.connect()

        item = {
            "event_id": str(event_id),
            "delivery_id": str(delivery_id),
            "enqueued_at": datetime.now(timezone.utc).isoformat(),
            "retry_count": 0,
            "summary": payload_summary or {}
        }

        # 1. Delivery Idempotency Check
        if self._is_redis_available and self._redis:
            try:
                idemp_key = f"{self.IDEMPOTENCY_PREFIX}{delivery_id}"
                is_new = await self._redis.set(idemp_key, event_id, nx=True, ex=86400)
                if not is_new:
                    logger.info("Redis idempotency hit for delivery %s. Skipping duplicate.", delivery_id)
                    return False

                await self._redis.lpush(self.QUEUE_KEY, json.dumps(item))
                self.metrics["enqueued"] += 1
            except Exception as e:
                logger.error("Redis enqueue failure, using memory fallback: %s", e)
                self._is_redis_available = False
                return await self._enqueue_memory(item, delivery_id)
        else:
            return await self._enqueue_memory(item, delivery_id)

        await stream_broker.broadcast("queue:enqueued", {
            "event_id": event_id,
            "delivery_id": delivery_id,
            "backend": self.metrics["backend"],
            "summary": payload_summary
        })
        return True

    async def _enqueue_memory(self, item: Dict[str, Any], delivery_id: str) -> bool:
        now = time.time()
        self._memory_idempotency = {
            k: exp for k, exp in self._memory_idempotency.items() if exp > now
        }
        if delivery_id in self._memory_idempotency:
            logger.info("Memory queue idempotency hit for delivery %s. Skipping duplicate.", delivery_id)
            return False

        self._memory_idempotency[delivery_id] = now + 86400  # 24h
        await self._memory_queue.put(item)
        self.metrics["enqueued"] += 1
        return True

    async def start_worker(self) -> None:
        """Starts background consumption worker task and transactional recovery scanner."""
        async with self._lock:
            if self._is_running:
                return
            self._is_running = True
            if self._redis is None and not self._is_redis_available and self.metrics["backend"] == "initializing":
                await self.connect()
            self._worker_task = asyncio.create_task(self._worker_loop())
            self._recovery_task = asyncio.create_task(self._recovery_loop())
            logger.info("Darkrai Queue Worker started (worker_id=%s, backend=%s).", self.worker_id, self.metrics["backend"])

    async def stop_worker(self) -> None:
        """Gracefully stops background worker and recovery scanner."""
        async with self._lock:
            self._is_running = False
            if self._worker_task:
                self._worker_task.cancel()
                try:
                    await self._worker_task
                except asyncio.CancelledError:
                    pass
                self._worker_task = None
            if self._recovery_task:
                self._recovery_task.cancel()
                try:
                    await self._recovery_task
                except asyncio.CancelledError:
                    pass
                self._recovery_task = None
            if self._retry_tasks:
                pending_retries = list(self._retry_tasks)
                for task in pending_retries:
                    task.cancel()
                await asyncio.gather(*pending_retries, return_exceptions=True)
                self._retry_tasks.clear()
            if self._redis:
                try:
                    if hasattr(self._redis, "aclose"):
                        await self._redis.aclose()
                    else:
                        await self._redis.close()
                except Exception:
                    pass
                self._redis = None
            logger.info("Darkrai Queue Worker stopped (worker_id=%s).", self.worker_id)

    async def _requeue_after_delay(self, item: Dict[str, Any], delay_seconds: float) -> None:
        """Sleeps for the backoff duration off the main loop, then re-enqueues the item."""
        try:
            await asyncio.sleep(delay_seconds)
            if not self._is_running:
                return
            if self._is_redis_available and self._redis:
                await self._redis.lpush(self.QUEUE_KEY, json.dumps(item))
            else:
                await self._memory_queue.put(item)
        except asyncio.CancelledError:
            return
        except Exception as exc:
            logger.error("Failed to re-enqueue event %s after delay: %s", item.get("event_id"), exc)

    async def _worker_loop(self) -> None:
        """Main consumer loop with exponential backoff and Dead-Letter Queue."""
        from backend.app.services.event_processor import process_webhook_event

        while self._is_running:
            item = None
            try:
                if self._is_redis_available and self._redis:
                    res = await self._redis.brpop(self.QUEUE_KEY, timeout=1)
                    if res:
                        _, raw_data = res
                        item = json.loads(raw_data)
                else:
                    try:
                        item = await asyncio.wait_for(self._memory_queue.get(), timeout=1.0)
                    except asyncio.TimeoutError:
                        item = None

                if not item:
                    continue

                event_id = item["event_id"]
                retry_count = item.get("retry_count", 0)

                await stream_broker.broadcast("queue:processing", {
                    "event_id": event_id,
                    "attempt": retry_count + 1,
                    "worker_id": self.worker_id,
                    "backend": self.metrics["backend"]
                })

                t0 = time.perf_counter()
                try:
                    try:
                        await process_webhook_event(event_id, worker_id=self.worker_id)
                    except TypeError:
                        await process_webhook_event(event_id)
                    duration_ms = round((time.perf_counter() - t0) * 1000, 2)
                    self._latency_samples.append(duration_ms)
                    self.metrics["processed"] += 1

                    await stream_broker.broadcast("queue:completed", {
                        "event_id": event_id,
                        "worker_id": self.worker_id,
                        "duration_ms": duration_ms
                    })
                except Exception as proc_err:
                    logger.error("Error processing event %s (attempt %d, worker %s): %s", event_id, retry_count + 1, self.worker_id, proc_err)
                    self.metrics["retries"] += 1

                    if retry_count + 1 < settings.MAX_EVENT_RETRIES:
                        item["retry_count"] = retry_count + 1
                        backoff_seconds = (2 ** retry_count) * 1.5
                        logger.warning(
                            "Re-enqueueing event %s for retry %d after %.1fs backoff",
                            event_id, item["retry_count"], backoff_seconds
                        )
                        await stream_broker.broadcast("queue:retry", {
                            "event_id": event_id,
                            "retry_count": item["retry_count"],
                            "next_attempt_in": backoff_seconds,
                            "error": str(proc_err)
                        }, level="WARNING")

                        retry_task = asyncio.create_task(
                            self._requeue_after_delay(item, backoff_seconds)
                        )
                        self._retry_tasks.add(retry_task)
                        retry_task.add_done_callback(self._retry_tasks.discard)
                    else:
                        item["failed_at"] = datetime.now(timezone.utc).isoformat()
                        item["final_error"] = str(proc_err)
                        self.metrics["dlq"] += 1

                        logger.critical("Event %s exceeded max retries. Routing to Dead-Letter Queue (DLQ).", event_id)
                        if self._is_redis_available and self._redis:
                            await self._redis.lpush(self.DLQ_KEY, json.dumps(item))
                        else:
                            self._memory_dlq.append(item)

                        await stream_broker.broadcast("queue:dlq", {
                            "event_id": event_id,
                            "final_error": str(proc_err),
                            "action": "moved_to_dlq"
                        }, level="ERROR")

            except asyncio.CancelledError:
                break
            except Exception as loop_err:
                logger.error("Queue worker loop error: %s", loop_err, exc_info=True)
                await asyncio.sleep(1.0)

    async def recover_stranded_events(self, stale_seconds: int = 300) -> int:
        """
        Transactional Outbox & Concurrency-Safe Recovery Scanner:
        1. Recovers stranded 'pending' events that were persisted to DB but never enqueued.
        2. Recovers abandoned 'processing' events where worker died (lease_expires_at <= now).
           Active jobs continuously renew their lease, guaranteeing slow jobs are never stolen.
        """
        from backend.app.db.session import async_session_maker
        from backend.app.models.event import WebhookEvent
        from backend.app.services.event_processor import process_webhook_event
        from sqlalchemy import select, or_

        recovered = 0
        now = datetime.now(timezone.utc)

        try:
            async with async_session_maker() as session:
                bind = session.get_bind()
                is_sqlite = bind.dialect.name == "sqlite" if bind else False

                # 1. Stranded pending events or retrying events whose in-memory backoff task was lost on shutdown
                pending_cutoff = now - timedelta(seconds=5)
                pending_stmt = (
                    select(WebhookEvent)
                    .where(
                        or_(
                            (WebhookEvent.status == "pending") & (WebhookEvent.created_at <= pending_cutoff),
                            (WebhookEvent.status == "retrying") & (
                                or_(
                                    WebhookEvent.updated_at <= pending_cutoff,
                                    (WebhookEvent.updated_at == None) & (WebhookEvent.created_at <= pending_cutoff),
                                )
                            ),
                        )
                    )
                    .order_by(WebhookEvent.created_at.asc())
                    .limit(settings.RECOVERY_SCAN_BATCH_SIZE)
                )
                if not is_sqlite:
                    pending_stmt = pending_stmt.with_for_update(skip_locked=True)
                pending_res = await session.execute(pending_stmt)
                pending_events = pending_res.scalars().all()

                for evt in pending_events:
                    logger.warning("Recovery scanner found stranded %s event %s. Claiming.", evt.status, evt.id)
                    try:
                        await process_webhook_event(str(evt.id), db=session, worker_id=self.worker_id)
                        recovered += 1
                        self.metrics["recovered"] += 1
                    except Exception as p_err:
                        logger.error("Failed processing recovered pending event %s: %s", evt.id, p_err)

                # 2. Abandoned processing events whose lease expired
                stale_stmt = (
                    select(WebhookEvent)
                    .where(
                        WebhookEvent.status == "processing",
                        or_(
                            WebhookEvent.lease_expires_at <= now,
                            (WebhookEvent.lease_expires_at == None) & (WebhookEvent.updated_at <= (now - timedelta(seconds=stale_seconds)))
                        )
                    )
                    .order_by(WebhookEvent.updated_at.asc())
                    .limit(settings.RECOVERY_SCAN_BATCH_SIZE)
                )
                if not is_sqlite:
                    stale_stmt = stale_stmt.with_for_update(skip_locked=True)
                stale_res = await session.execute(stale_stmt)
                stale_events = stale_res.scalars().all()

                for evt in stale_events:
                    current_retries = evt.retry_count or 0
                    if current_retries < settings.MAX_EVENT_RETRIES:
                        logger.warning(
                            "Recovery scanner detected expired lease on event %s (worker: %s, attempt %d). Reclaiming.",
                            evt.id, evt.worker_id, current_retries + 1
                        )
                        evt.status = "pending"
                        evt.retry_count = current_retries + 1
                        evt.worker_id = None
                        evt.lease_expires_at = None
                        evt.updated_at = now
                        await session.commit()
                        try:
                            await process_webhook_event(str(evt.id), db=session, worker_id=self.worker_id)
                            recovered += 1
                            self.metrics["recovered"] += 1
                        except Exception as re_err:
                            logger.error("Failed re-processing expired lease event %s: %s", evt.id, re_err)
                    else:
                        logger.critical("Event %s lease expired and max retries reached. Routing to DLQ.", evt.id)
                        evt.status = "dlq"
                        evt.worker_id = None
                        evt.lease_expires_at = None
                        evt.error_message = f"Worker lease expired after {current_retries} attempts"
                        evt.updated_at = now
                        await session.commit()
                        self.metrics["dlq"] += 1
                        await stream_broker.broadcast("queue:dlq", {
                            "event_id": str(evt.id),
                            "final_error": evt.error_message,
                            "action": "moved_to_dlq"
                        }, level="ERROR")

        except Exception as scan_err:
            logger.error("Error during recovery scan: %s", scan_err, exc_info=True)

        return recovered

    async def _remove_ids_from_redis_dlq(self, target_str_ids: set[str]) -> None:
        """
        Safely removes only the specified event_ids from the Redis DLQ list (`darkrai:queue:dlq`).
        Preserves all other tenants' entries and handles malformed entries or connection errors gracefully.
        """
        if not target_str_ids or not self._is_redis_available or not self._redis:
            return

        try:
            raw_entries = await self._redis.lrange(self.DLQ_KEY, 0, -1)
            if not raw_entries:
                return

            entries_to_remove: set[str] = set()
            for raw_entry in raw_entries:
                try:
                    parsed = json.loads(raw_entry)
                except (TypeError, ValueError):
                    continue
                if isinstance(parsed, dict) and str(parsed.get("event_id")) in target_str_ids:
                    entries_to_remove.add(raw_entry)

            for raw_entry in entries_to_remove:
                await self._redis.lrem(self.DLQ_KEY, 0, raw_entry)
        except Exception as redis_err:
            logger.error(
                "Failed to synchronize Redis DLQ after PostgreSQL replay (PostgreSQL state preserved): %s",
                redis_err,
            )

    async def _collect_dlq_candidate_ids(self) -> set[UUID]:
        """Collects valid UUID event_ids currently tracked in Redis or in-memory DLQ."""
        candidate_ids: set[UUID] = set()
        for item in self._memory_dlq:
            raw_id = item.get("event_id") if isinstance(item, dict) else None
            if raw_id:
                try:
                    candidate_ids.add(UUID(str(raw_id)))
                except (TypeError, ValueError):
                    continue

        if self._is_redis_available and self._redis:
            try:
                raw_entries = await self._redis.lrange(self.DLQ_KEY, 0, -1)
                for raw_entry in raw_entries:
                    try:
                        parsed = json.loads(raw_entry)
                    except (TypeError, ValueError):
                        continue
                    raw_id = parsed.get("event_id") if isinstance(parsed, dict) else None
                    if raw_id:
                        try:
                            candidate_ids.add(UUID(str(raw_id)))
                        except (TypeError, ValueError):
                            continue
            except Exception as redis_err:
                logger.warning("Could not inspect Redis DLQ candidates during replay: %s", redis_err)

        return candidate_ids

    async def replay_dlq(
        self,
        repo_ids: Optional[Sequence[UUID]] = None,
        event_ids: Optional[Sequence[UUID]] = None,
        user_id: Optional[str] = None,
    ) -> int:
        """
        Replays Dead-Letter Queue (DLQ) events by resetting their status to 'pending',
        strictly scoped to the caller's authorized repository IDs, and removes only the
        replayed (or owned already-processed) event IDs from Redis and in-memory DLQs.
        Never updates or deletes any rows/entries when repo_ids is empty or missing.
        """
        from backend.app.db.session import async_session_maker
        from backend.app.models.event import WebhookEvent
        from sqlalchemy import select, update

        if not repo_ids:
            logger.info("DLQ Replay: No accessible repositories provided; skipping replay.")
            return 0

        if event_ids is not None and len(event_ids) == 0:
            logger.info("DLQ Replay: Explicit empty event_ids list provided; skipping replay.")
            return 0

        parsed_repo_ids = list(
            dict.fromkeys(r if isinstance(r, UUID) else UUID(str(r)) for r in repo_ids)
        )
        parsed_event_ids = (
            list(dict.fromkeys(i if isinstance(i, UUID) else UUID(str(i)) for i in event_ids))
            if event_ids is not None
            else None
        )

        replayed = 0
        eligible_ids: List[UUID] = []
        stale_owned_ids: List[UUID] = []
        now = datetime.now(timezone.utc)

        async with async_session_maker() as session:
            eligible_stmt = select(WebhookEvent.id).where(
                WebhookEvent.repository_id.in_(parsed_repo_ids),
                WebhookEvent.status.in_(["dlq", "failed"]),
            )
            if parsed_event_ids is not None:
                eligible_stmt = eligible_stmt.where(WebhookEvent.id.in_(parsed_event_ids))

            eligible_res = await session.execute(eligible_stmt)
            eligible_ids = [row[0] for row in eligible_res.all()]

            if eligible_ids:
                stmt = (
                    update(WebhookEvent)
                    .where(
                        WebhookEvent.id.in_(eligible_ids),
                        WebhookEvent.repository_id.in_(parsed_repo_ids),
                        WebhookEvent.status.in_(["dlq", "failed"]),
                    )
                    .values(
                        status="pending",
                        retry_count=0,
                        worker_id=None,
                        lease_expires_at=None,
                        error_message=None,
                        updated_at=now,
                    )
                )
                res = await session.execute(stmt)
                await session.commit()
                replayed = res.rowcount or 0

            # Identify owned events already replayed/processed so stale DLQ entries can be cleaned idempotently
            stale_lookup_ids: Optional[List[UUID]] = parsed_event_ids
            if stale_lookup_ids is None and (self._memory_dlq or (self._is_redis_available and self._redis)):
                dlq_candidates = await self._collect_dlq_candidate_ids()
                eligible_set = set(eligible_ids)
                remaining_candidates = [eid for eid in dlq_candidates if eid not in eligible_set]
                stale_lookup_ids = remaining_candidates if remaining_candidates else []

            if stale_lookup_ids:
                stale_stmt = select(WebhookEvent.id).where(
                    WebhookEvent.repository_id.in_(parsed_repo_ids),
                    WebhookEvent.id.in_(stale_lookup_ids),
                    WebhookEvent.status.notin_(["dlq", "failed"]),
                )
                stale_res = await session.execute(stale_stmt)
                stale_owned_ids = [row[0] for row in stale_res.all()]

        cleanup_str_ids = {str(eid) for eid in eligible_ids} | {str(eid) for eid in stale_owned_ids}

        if cleanup_str_ids and self._memory_dlq:
            self._memory_dlq = [
                item for item in self._memory_dlq
                if str(item.get("event_id")) not in cleanup_str_ids
            ]

        if cleanup_str_ids:
            await self._remove_ids_from_redis_dlq(cleanup_str_ids)

        self.metrics["replayed"] += replayed
        logger.info("DLQ Replay: Successfully requeued %d dead-letter events for re-processing.", replayed)
        await stream_broker.broadcast(
            "queue:dlq_replayed",
            {"replayed_count": replayed},
            user_id=user_id,
        )
        return replayed

    async def get_queue_depth(self) -> int:
        """Returns the current number of items waiting in the Redis or in-memory queue."""
        if self._is_redis_available and self._redis:
            try:
                return await self._redis.llen(self.QUEUE_KEY)
            except Exception:
                return self._memory_queue.qsize()
        return self._memory_queue.qsize()

    async def get_queue_age_seconds(self) -> float:
        """Returns the age (in seconds) of the oldest pending event in the database."""
        from backend.app.db.session import async_session_maker
        from backend.app.models.event import WebhookEvent
        from sqlalchemy import select, func

        try:
            async with async_session_maker() as session:
                res = await session.execute(
                    select(func.min(WebhookEvent.created_at))
                    .where(WebhookEvent.status == "pending")
                )
                oldest = res.scalar_one_or_none()
                if oldest:
                    if oldest.tzinfo is None:
                        oldest = oldest.replace(tzinfo=timezone.utc)
                    return round(max(0.0, (datetime.now(timezone.utc) - oldest).total_seconds()), 1)
        except Exception as e:
            logger.debug("Could not compute queue age: %s", e)
        return 0.0

    async def _recovery_loop(self) -> None:
        """Background loop executing transactional outbox recovery scans every 15 seconds."""
        try:
            await asyncio.sleep(2.0)
        except asyncio.CancelledError:
            return

        while self._is_running:
            try:
                await self.recover_stranded_events()
            except Exception as loop_err:
                logger.error("Recovery loop encountered an error: %s", loop_err, exc_info=True)

            try:
                await asyncio.sleep(15.0)
            except asyncio.CancelledError:
                break

    @staticmethod
    def _build_queue_alerts(queue_age: float, dlq_count: int) -> List[Dict[str, str]]:
        """Builds operational alerts from queue lag and DLQ depth."""
        alerts: List[Dict[str, str]] = []
        if queue_age > 120.0:
            alerts.append({"severity": "CRITICAL", "message": f"Queue age exceeded threshold: oldest event is {queue_age}s old."})
        elif queue_age > 30.0:
            alerts.append({"severity": "WARNING", "message": f"Queue lag detected: oldest event is {queue_age}s old."})

        if dlq_count > 0:
            alerts.append({"severity": "WARNING", "message": f"Dead-letter events present: {dlq_count} failed events awaiting replay."})
        return alerts

    def get_operational_metrics(self) -> Dict[str, Any]:
        """
        Returns instance-wide worker and queue engine operational metrics.
        Contains NO tenant-specific event counts or activity volume.
        """
        samples = list(self._latency_samples)
        avg_latency_ms = round(sum(samples) / len(samples), 1) if samples else 0.0
        sorted_samples = sorted(samples)
        p95_latency_ms = sorted_samples[int(len(sorted_samples) * 0.95)] if sorted_samples else 0.0
        return {
            "worker_id": self.worker_id,
            "backend": self.metrics["backend"],
            "redis_persistence": self.metrics["redis_persistence"],
            "is_running": self._is_running,
            "avg_latency_ms": avg_latency_ms,
            "p95_latency_ms": p95_latency_ms,
        }

    async def get_tenant_queue_stats(
        self,
        db: Any,
        repo_ids: Sequence[UUID],
        user_id: Optional[UUID] = None,
    ) -> Dict[str, Any]:
        """
        Returns dashboard queue telemetry strictly scoped to the caller's repositories.

        - Tenant-scoped metrics (queried from PostgreSQL WebhookEvent for `repo_ids`):
          `pending_events`, `dlq_events`, `queue_age_seconds`, `total_enqueued`,
          `total_processed`, `total_retries`, `total_dlq`, `alerts`.
        - Instance-wide operational metrics (global runtime metadata; no tenant volume):
          `worker_id`, `backend`, `redis_persistence`, `is_running`,
          `avg_latency_ms`, `p95_latency_ms`.
        """
        from backend.app.models.event import WebhookEvent
        from backend.app.models.repository import Repository
        from sqlalchemy import select, func

        operational = self.get_operational_metrics()
        pending_count = 0
        dlq_count = 0
        total_enqueued = 0
        total_processed = 0
        total_retries = 0
        queue_age = 0.0

        if repo_ids:
            parsed_repo_ids = list(
                dict.fromkeys(r if isinstance(r, UUID) else UUID(str(r)) for r in repo_ids)
            )
            stmt = (
                select(
                    func.count(WebhookEvent.id).label("total_enqueued"),
                    func.count(WebhookEvent.id)
                    .filter(WebhookEvent.status.in_(["pending", "retrying", "processing"]))
                    .label("pending_events"),
                    func.count(WebhookEvent.id)
                    .filter(WebhookEvent.status.in_(["dlq", "failed"]))
                    .label("dlq_events"),
                    func.count(WebhookEvent.id)
                    .filter(WebhookEvent.status == "completed")
                    .label("total_processed"),
                    func.coalesce(func.sum(WebhookEvent.retry_count), 0).label("total_retries"),
                    func.min(WebhookEvent.created_at)
                    .filter(WebhookEvent.status.in_(["pending", "retrying"]))
                    .label("oldest_pending_at"),
                )
                .join(WebhookEvent.repository)
                .where(WebhookEvent.repository_id.in_(parsed_repo_ids))
            )
            if user_id is not None:
                stmt = stmt.where(Repository.user_id == user_id)

            row = (await db.execute(stmt)).one()
            total_enqueued = int(row.total_enqueued or 0)
            pending_count = int(row.pending_events or 0)
            dlq_count = int(row.dlq_events or 0)
            total_processed = int(row.total_processed or 0)
            total_retries = int(row.total_retries or 0)

            oldest_pending = row.oldest_pending_at
            if oldest_pending is not None:
                if oldest_pending.tzinfo is None:
                    oldest_pending = oldest_pending.replace(tzinfo=timezone.utc)
                queue_age = round(
                    max(0.0, (datetime.now(timezone.utc) - oldest_pending).total_seconds()),
                    1,
                )

        alerts = self._build_queue_alerts(queue_age, dlq_count)
        tenant_metrics = {
            "pending_events": pending_count,
            "dlq_events": dlq_count,
            "queue_age_seconds": queue_age,
            "total_enqueued": total_enqueued,
            "total_processed": total_processed,
            "total_retries": total_retries,
            "total_dlq": dlq_count,
            "alerts": alerts,
        }

        return {
            **operational,
            **tenant_metrics,
            "scope": "tenant",
            "operational": operational,
            "tenant_metrics": tenant_metrics,
        }

    async def get_queue_stats(self) -> Dict[str, Any]:
        """Returns global instance-wide runtime telemetry for internal operations."""
        pending_count = 0
        dlq_count = 0
        if self._is_redis_available and self._redis:
            try:
                pending_count = await self._redis.llen(self.QUEUE_KEY)
                dlq_count = await self._redis.llen(self.DLQ_KEY)
            except Exception:
                pending_count = self._memory_queue.qsize()
                dlq_count = len(self._memory_dlq)
        else:
            pending_count = self._memory_queue.qsize()
            dlq_count = len(self._memory_dlq)

        queue_age = await self.get_queue_age_seconds()
        operational = self.get_operational_metrics()
        alerts = self._build_queue_alerts(queue_age, dlq_count)

        return {
            **operational,
            "pending_events": pending_count,
            "dlq_events": dlq_count,
            "queue_age_seconds": queue_age,
            "total_enqueued": self.metrics["enqueued"],
            "total_processed": self.metrics["processed"],
            "total_retries": self.metrics["retries"],
            "total_dlq": self.metrics["dlq"],
            "total_recovered": self.metrics["recovered"],
            "total_replayed": self.metrics["replayed"],
            "alerts": alerts,
        }

# Global singleton queue instance
event_queue = EventQueue()
