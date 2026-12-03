import asyncio
import json
import os
import uuid
from typing import Optional

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import settings
from backend.app.models.event import WebhookEvent
from backend.app.models.repository import Repository
from backend.app.models.user import User
from backend.app.services.encryption import encrypt_token
from backend.app.services.event_stream import EventStreamBroker
from backend.app.services.queue import EventQueue


def _get_test_redis_url() -> str:
    url = os.environ.get("TEST_REDIS_URL", "").strip()
    if not url:
        pytest.skip("Redis integration tests run when TEST_REDIS_URL points to Redis.")
    return url


@pytest.mark.redis
@pytest.mark.integration
@pytest.mark.asyncio
async def test_redis_integration_lpush_brpop_and_dlq_replay(db_session: AsyncSession):
    """
    Exercises EventQueue against a live Redis server:
    - SET NX EX delivery idempotency
    - LPUSH / BRPOP FIFO queue roundtrip
    - Tenant-scoped DLQ replay removing only replayed entries from darkrai:queue:dlq
    """
    redis_url = _get_test_redis_url()

    orig_redis_url = settings.REDIS_URL
    orig_use_redis = settings.USE_REDIS_QUEUE
    settings.REDIS_URL = redis_url
    settings.USE_REDIS_QUEUE = True

    queue = EventQueue()
    user_a: Optional[User] = None
    user_b: Optional[User] = None
    repo_a: Optional[Repository] = None
    repo_b: Optional[Repository] = None
    evt_a: Optional[WebhookEvent] = None
    evt_b: Optional[WebhookEvent] = None
    deliv_a = uuid.uuid4()
    deliv_b = uuid.uuid4()

    try:
        connected = await queue.connect()
        assert connected is True
        assert queue.metrics["backend"] == "redis"
        assert queue._redis is not None

        # Ensure clean queue/DLQ keys before running assertions
        await queue._redis.delete(
            queue.QUEUE_KEY,
            queue.DLQ_KEY,
            f"{queue.IDEMPOTENCY_PREFIX}{deliv_a}",
            f"{queue.IDEMPOTENCY_PREFIX}{deliv_b}",
        )

        user_a = User(
            github_user_id=720001,
            github_username="redis_int_a",
            github_access_token_encrypted=encrypt_token("tok_ra"),
        )
        user_b = User(
            github_user_id=720002,
            github_username="redis_int_b",
            github_access_token_encrypted=encrypt_token("tok_rb"),
        )
        db_session.add_all([user_a, user_b])
        await db_session.flush()

        repo_a = Repository(
            user_id=user_a.id,
            github_repo_id=72000101,
            name="redis-repo-a",
            owner="redis_int_a",
            full_name="redis_int_a/redis-repo-a",
            is_active=True,
        )
        repo_b = Repository(
            user_id=user_b.id,
            github_repo_id=72000201,
            name="redis-repo-b",
            owner="redis_int_b",
            full_name="redis_int_b/redis-repo-b",
            is_active=True,
        )
        db_session.add_all([repo_a, repo_b])
        await db_session.flush()

        evt_a = WebhookEvent(
            repository_id=repo_a.id,
            delivery_id=deliv_a,
            event_type="issues",
            payload={"issue": {"title": "Redis integration A"}},
            status="dlq",
            retry_count=3,
        )
        evt_b = WebhookEvent(
            repository_id=repo_b.id,
            delivery_id=deliv_b,
            event_type="issues",
            payload={"issue": {"title": "Redis integration B"}},
            status="dlq",
            retry_count=3,
        )
        db_session.add_all([evt_a, evt_b])
        await db_session.commit()

        # Enqueue both events + verify duplicate delivery_id is rejected by live Redis SET NX EX
        assert await queue.enqueue(str(evt_a.id), str(deliv_a), {"repo": repo_a.full_name}) is True
        assert await queue.enqueue(str(evt_a.id), str(deliv_a), {"repo": repo_a.full_name}) is False
        assert await queue.enqueue(str(evt_b.id), str(deliv_b), {"repo": repo_b.full_name}) is True
        assert await queue.get_queue_depth() == 2

        # Pop via BRPOP in FIFO order and move to Redis DLQ
        popped_1 = await queue._redis.brpop(queue.QUEUE_KEY, timeout=2)
        popped_2 = await queue._redis.brpop(queue.QUEUE_KEY, timeout=2)
        assert popped_1 is not None and popped_2 is not None
        item_1 = json.loads(popped_1[1])
        item_2 = json.loads(popped_2[1])
        assert item_1["event_id"] == str(evt_a.id)
        assert item_2["event_id"] == str(evt_b.id)

        await queue._redis.lpush(queue.DLQ_KEY, json.dumps(item_1))
        await queue._redis.lpush(queue.DLQ_KEY, json.dumps(item_2))
        assert await queue._redis.llen(queue.DLQ_KEY) == 2

        # Replay only Tenant A's event -> Tenant B's item must remain in Redis DLQ
        replayed = await queue.replay_dlq(
            repo_ids=[repo_a.id],
            event_ids=[evt_a.id],
            user_id=str(user_a.id),
        )
        assert replayed == 1

        await db_session.refresh(evt_a)
        await db_session.refresh(evt_b)
        assert evt_a.status == "pending"
        assert evt_b.status == "dlq"

        assert await queue._redis.llen(queue.DLQ_KEY) == 1
        remaining = [json.loads(raw)["event_id"] for raw in await queue._redis.lrange(queue.DLQ_KEY, 0, -1)]
        assert remaining == [str(evt_b.id)]
    finally:
        if queue._redis is not None:
            try:
                await queue._redis.delete(
                    queue.QUEUE_KEY,
                    queue.DLQ_KEY,
                    f"{queue.IDEMPOTENCY_PREFIX}{deliv_a}",
                    f"{queue.IDEMPOTENCY_PREFIX}{deliv_b}",
                )
            except Exception:
                pass
            await queue.stop_worker()

        repo_ids_to_clean = [r.id for r in (repo_a, repo_b) if r is not None]
        if repo_ids_to_clean:
            await db_session.execute(
                delete(WebhookEvent).where(WebhookEvent.repository_id.in_(repo_ids_to_clean))
            )
        for obj in (repo_a, repo_b, user_a, user_b):
            if obj is not None:
                await db_session.delete(obj)
        await db_session.commit()

        settings.REDIS_URL = orig_redis_url
        settings.USE_REDIS_QUEUE = orig_use_redis


@pytest.mark.redis
@pytest.mark.integration
@pytest.mark.asyncio
async def test_redis_integration_pubsub_forwarding_and_self_origin_dedup():
    """
    Exercises EventStreamBroker cross-process Redis Pub/Sub against a live Redis server:
    - Worker publisher forwards events to API subscriber SSE queue
    - Tenant filtering excludes unrelated subscribers
    - Self-origin messages are not delivered twice
    """
    redis_url = _get_test_redis_url()

    orig_redis_url = settings.REDIS_URL
    orig_use_redis = settings.USE_REDIS_QUEUE
    settings.REDIS_URL = redis_url
    settings.USE_REDIS_QUEUE = True

    api_broker = EventStreamBroker(buffer_size=20)
    worker_broker = EventStreamBroker(buffer_size=20)

    try:
        assert await api_broker.start_pubsub(subscribe=True) is True
        assert await worker_broker.start_pubsub(subscribe=False) is True

        tenant1_q = await api_broker.register_sse_subscriber(user_id="redis-tenant-1")
        tenant2_q = await api_broker.register_sse_subscriber(user_id="redis-tenant-2")

        # Allow subscriber loop a moment to register SUBSCRIBE on Redis
        await asyncio.sleep(0.25)

        await worker_broker.broadcast(
            "queue:completed",
            {"event_id": "evt-live-pubsub", "duration_ms": 12.5},
            user_id="redis-tenant-1",
        )

        forwarded = await asyncio.wait_for(tenant1_q.get(), timeout=3.0)
        assert forwarded["type"] == "queue:completed"
        assert forwarded["data"]["event_id"] == "evt-live-pubsub"
        assert tenant2_q.empty()

        # Verify self-origin dedup: broadcast on api_broker should arrive only once locally
        await api_broker.broadcast(
            "api:self_check",
            {"ping": True},
            user_id="redis-tenant-1",
        )
        local_msg = await asyncio.wait_for(tenant1_q.get(), timeout=1.0)
        assert local_msg["type"] == "api:self_check"
        await asyncio.sleep(0.25)
        assert tenant1_q.empty()
    finally:
        await worker_broker.stop_pubsub()
        await api_broker.stop_pubsub()
        settings.REDIS_URL = orig_redis_url
        settings.USE_REDIS_QUEUE = orig_use_redis
