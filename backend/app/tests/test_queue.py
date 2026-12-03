import asyncio
import json
import uuid
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.event import WebhookEvent
from backend.app.models.repository import Repository
from backend.app.models.user import User
from backend.app.services.encryption import encrypt_token
from backend.app.services.queue import EventQueue
from backend.app.utils.jwt import create_session_token


class _FakeRedisListClient:
    """Minimal async Redis list mock supporting lpush, lrange, lrem, and llen."""

    def __init__(self):
        self.lists: dict[str, list[str]] = {}

    async def lpush(self, key: str, value: str) -> int:
        items = self.lists.setdefault(key, [])
        items.insert(0, value)
        return len(items)

    async def lrange(self, key: str, start: int, end: int) -> list[str]:
        items = self.lists.get(key, [])
        if end == -1:
            return list(items[start:])
        return list(items[start : end + 1])

    async def lrem(self, key: str, count: int, value: str) -> int:
        items = self.lists.get(key, [])
        removed = 0
        if count == 0:
            new_items = [x for x in items if x != value]
            removed = len(items) - len(new_items)
            self.lists[key] = new_items
        return removed

    async def llen(self, key: str) -> int:
        return len(self.lists.get(key, []))

@pytest.mark.asyncio
async def test_queue_enqueue_and_idempotency():
    queue = EventQueue()
    queue._is_redis_available = False
    queue.metrics["backend"] = "in_memory"

    delivery_id = str(uuid.uuid4())
    event_id = str(uuid.uuid4())

    enqueued = await queue.enqueue(event_id, delivery_id, {"repo": "test/repo"})
    assert enqueued is True
    assert queue.metrics["enqueued"] == 1

    duplicate_enqueued = await queue.enqueue(str(uuid.uuid4()), delivery_id)
    assert duplicate_enqueued is False
    assert queue.metrics["enqueued"] == 1

@pytest.mark.asyncio
async def test_queue_telemetry_stats():
    queue = EventQueue()
    queue._is_redis_available = False
    queue.metrics["backend"] = "in_memory"

    stats = await queue.get_queue_stats()
    assert "backend" in stats
    assert "pending_events" in stats
    assert "dlq_events" in stats
    assert "total_enqueued" in stats
    assert stats["backend"] == "in_memory"

@pytest.mark.asyncio
async def test_queue_worker_execution_and_dlq(monkeypatch):
    queue = EventQueue()
    queue._is_redis_available = False
    queue.metrics["backend"] = "in_memory"

    call_count = 0
    async def failing_processor(event_id: str):
        nonlocal call_count
        call_count += 1
        raise RuntimeError("Simulated transient processing failure")

    import backend.app.services.event_processor as ep
    monkeypatch.setattr(ep, "process_webhook_event", failing_processor)

    delivery_id = str(uuid.uuid4())
    event_id = str(uuid.uuid4())
    await queue.enqueue(event_id, delivery_id)

    await queue.start_worker()
    await asyncio.sleep(0.1)
    await queue.stop_worker()

    assert call_count >= 1


@pytest.mark.asyncio
async def test_redis_dlq_replay_partial_and_tenant_isolation(db_session: AsyncSession):
    """
    Verifies that Redis DLQ replay removes only the replayed tenant's event IDs
    from `darkrai:queue:dlq` and `_memory_dlq` while preserving other tenants'
    events and un-targeted entries, and safely handles duplicate/missing/processed IDs.
    """
    user_a = User(
        github_user_id=710001,
        github_username="redis_dlq_a",
        github_access_token_encrypted=encrypt_token("tok_a"),
    )
    user_b = User(
        github_user_id=710002,
        github_username="redis_dlq_b",
        github_access_token_encrypted=encrypt_token("tok_b"),
    )
    db_session.add_all([user_a, user_b])
    await db_session.flush()

    repo_a = Repository(
        user_id=user_a.id,
        github_repo_id=71000101,
        name="repo-a",
        owner="redis_dlq_a",
        full_name="redis_dlq_a/repo-a",
        is_active=True,
    )
    repo_b = Repository(
        user_id=user_b.id,
        github_repo_id=71000201,
        name="repo-b",
        owner="redis_dlq_b",
        full_name="redis_dlq_b/repo-b",
        is_active=True,
    )
    db_session.add_all([repo_a, repo_b])
    await db_session.flush()

    evt_a1 = WebhookEvent(
        repository_id=repo_a.id,
        delivery_id=uuid.uuid4(),
        event_type="issues",
        payload={"issue": {"title": "A1"}},
        status="dlq",
        retry_count=3,
    )
    evt_a2 = WebhookEvent(
        repository_id=repo_a.id,
        delivery_id=uuid.uuid4(),
        event_type="issues",
        payload={"issue": {"title": "A2"}},
        status="failed",
        retry_count=3,
    )
    evt_a_completed = WebhookEvent(
        repository_id=repo_a.id,
        delivery_id=uuid.uuid4(),
        event_type="issues",
        payload={"issue": {"title": "A already processed"}},
        status="completed",
        retry_count=0,
    )
    evt_b1 = WebhookEvent(
        repository_id=repo_b.id,
        delivery_id=uuid.uuid4(),
        event_type="issues",
        payload={"issue": {"title": "B1"}},
        status="dlq",
        retry_count=3,
    )
    db_session.add_all([evt_a1, evt_a2, evt_a_completed, evt_b1])
    await db_session.commit()

    fake_redis = _FakeRedisListClient()
    queue = EventQueue()
    queue._redis = fake_redis
    queue._is_redis_available = True
    queue.metrics["backend"] = "redis"

    # Seed Redis DLQ (including duplicate entry for A1, stale entry for completed A, and tenant B)
    for eid in (evt_a1.id, evt_a1.id, evt_a2.id, evt_a_completed.id, evt_b1.id):
        payload = json.dumps({"event_id": str(eid), "final_error": "err"})
        await fake_redis.lpush(queue.DLQ_KEY, payload)
        queue._memory_dlq.append({"event_id": str(eid)})

    # 1. Partial replay of A1 (with duplicate ID, missing UUID, already-completed A, and unrelated tenant B ID)
    missing_id = uuid.uuid4()
    replayed_partial = await queue.replay_dlq(
        repo_ids=[repo_a.id],
        event_ids=[evt_a1.id, evt_a1.id, evt_b1.id, evt_a_completed.id, missing_id],
        user_id=str(user_a.id),
    )
    assert replayed_partial == 1

    await db_session.refresh(evt_a1)
    await db_session.refresh(evt_a2)
    await db_session.refresh(evt_b1)
    assert evt_a1.status == "pending"
    assert evt_a2.status == "failed"  # Untargeted A2 remains untouched
    assert evt_b1.status == "dlq"     # Tenant B untouched

    remaining_redis_ids = [
        json.loads(raw)["event_id"]
        for raw in await fake_redis.lrange(queue.DLQ_KEY, 0, -1)
    ]
    assert str(evt_a1.id) not in remaining_redis_ids
    assert str(evt_a_completed.id) not in remaining_redis_ids
    assert str(evt_a2.id) in remaining_redis_ids
    assert str(evt_b1.id) in remaining_redis_ids
    assert await fake_redis.llen(queue.DLQ_KEY) == 2

    remaining_mem_ids = [item["event_id"] for item in queue._memory_dlq]
    assert remaining_mem_ids == [str(evt_a2.id), str(evt_b1.id)]

    # 2. Idempotent repeat replay of A1 returns 0 and leaves A2 and B1 intact
    assert await queue.replay_dlq(repo_ids=[repo_a.id], event_ids=[evt_a1.id]) == 0
    assert await fake_redis.llen(queue.DLQ_KEY) == 2

    # 3. Full replay for tenant A (event_ids=None) clears A2 from Redis & memory while preserving tenant B
    replayed_rest = await queue.replay_dlq(repo_ids=[repo_a.id], event_ids=None, user_id=str(user_a.id))
    assert replayed_rest == 1

    await db_session.refresh(evt_a2)
    await db_session.refresh(evt_b1)
    assert evt_a2.status == "pending"
    assert evt_b1.status == "dlq"

    final_redis_ids = [
        json.loads(raw)["event_id"]
        for raw in await fake_redis.lrange(queue.DLQ_KEY, 0, -1)
    ]
    assert final_redis_ids == [str(evt_b1.id)]
    assert [item["event_id"] for item in queue._memory_dlq] == [str(evt_b1.id)]

    for obj in (evt_a1, evt_a2, evt_a_completed, evt_b1, repo_a, repo_b, user_a, user_b):
        await db_session.delete(obj)
    await db_session.commit()


@pytest.mark.asyncio
async def test_dlq_replay_when_redis_unavailable(db_session: AsyncSession):
    """
    Verifies that Redis connection errors during DLQ replay do not fail the replay
    or corrupt PostgreSQL or in-memory DLQ state.
    """
    user = User(
        github_user_id=710003,
        github_username="redis_down_user",
        github_access_token_encrypted=encrypt_token("tok_down"),
    )
    db_session.add(user)
    await db_session.flush()

    repo = Repository(
        user_id=user.id,
        github_repo_id=71000301,
        name="down-repo",
        owner="redis_down_user",
        full_name="redis_down_user/down-repo",
        is_active=True,
    )
    db_session.add(repo)
    await db_session.flush()

    evt = WebhookEvent(
        repository_id=repo.id,
        delivery_id=uuid.uuid4(),
        event_type="pull_request",
        payload={"pull_request": {"title": "Redis down"}},
        status="dlq",
        retry_count=3,
    )
    other_evt_id = str(uuid.uuid4())
    db_session.add(evt)
    await db_session.commit()

    broken_redis = AsyncMock()
    broken_redis.lrange.side_effect = ConnectionError("Redis connection refused")
    broken_redis.lrem.side_effect = ConnectionError("Redis connection refused")

    queue = EventQueue()
    queue._redis = broken_redis
    queue._is_redis_available = True
    queue.metrics["backend"] = "redis"
    queue._memory_dlq = [{"event_id": str(evt.id)}, {"event_id": other_evt_id}]

    replayed = await queue.replay_dlq(repo_ids=[repo.id], event_ids=[evt.id])
    assert replayed == 1

    await db_session.refresh(evt)
    assert evt.status == "pending"
    assert evt.retry_count == 0
    assert queue._memory_dlq == [{"event_id": other_evt_id}]

    for obj in (evt, repo, user):
        await db_session.delete(obj)
    await db_session.commit()


@pytest.mark.asyncio
async def test_dashboard_queue_telemetry_tenant_isolation(
    client: AsyncClient, db_session: AsyncSession
):
    """
    Verifies that GET /api/v1/dashboard/queue returns strictly tenant-scoped
    pending_events, dlq_events, queue_age_seconds, and event volume counters,
    never exposing another tenant's queue activity while keeping operational metrics separate.
    """
    tenant_a = User(
        github_user_id=710004,
        github_username="queue_tenant_a",
        github_access_token_encrypted=encrypt_token("tok_qa"),
    )
    tenant_b = User(
        github_user_id=710005,
        github_username="queue_tenant_b",
        github_access_token_encrypted=encrypt_token("tok_qb"),
    )
    tenant_empty = User(
        github_user_id=710006,
        github_username="queue_tenant_empty",
        github_access_token_encrypted=encrypt_token("tok_qe"),
    )
    db_session.add_all([tenant_a, tenant_b, tenant_empty])
    await db_session.flush()

    repo_a = Repository(
        user_id=tenant_a.id,
        github_repo_id=71000401,
        name="qa-repo",
        owner="queue_tenant_a",
        full_name="queue_tenant_a/qa-repo",
        is_active=True,
    )
    repo_b = Repository(
        user_id=tenant_b.id,
        github_repo_id=71000501,
        name="qb-repo",
        owner="queue_tenant_b",
        full_name="queue_tenant_b/qb-repo",
        is_active=True,
    )
    db_session.add_all([repo_a, repo_b])
    await db_session.flush()

    now = datetime.now(timezone.utc)
    # Tenant A: 1 pending (10s old), 1 processing, 1 dlq, 1 completed
    db_session.add_all([
        WebhookEvent(
            repository_id=repo_a.id,
            delivery_id=uuid.uuid4(),
            event_type="issues",
            payload={"issue": {"title": "A pending"}},
            status="pending",
            retry_count=0,
            created_at=now - timedelta(seconds=10),
        ),
        WebhookEvent(
            repository_id=repo_a.id,
            delivery_id=uuid.uuid4(),
            event_type="issues",
            payload={"issue": {"title": "A processing"}},
            status="processing",
            retry_count=1,
            created_at=now - timedelta(seconds=5),
        ),
        WebhookEvent(
            repository_id=repo_a.id,
            delivery_id=uuid.uuid4(),
            event_type="issues",
            payload={"issue": {"title": "A dlq"}},
            status="dlq",
            retry_count=3,
        ),
        WebhookEvent(
            repository_id=repo_a.id,
            delivery_id=uuid.uuid4(),
            event_type="issues",
            payload={"issue": {"title": "A done"}},
            status="completed",
            retry_count=0,
        ),
        # Tenant B: 3 pending (200s old -> critical lag for B only), 2 failed/dlq
        WebhookEvent(
            repository_id=repo_b.id,
            delivery_id=uuid.uuid4(),
            event_type="pull_request",
            payload={"pull_request": {"title": "B old pending"}},
            status="pending",
            retry_count=0,
            created_at=now - timedelta(seconds=200),
        ),
        WebhookEvent(
            repository_id=repo_b.id,
            delivery_id=uuid.uuid4(),
            event_type="pull_request",
            payload={"pull_request": {"title": "B pending 2"}},
            status="pending",
            retry_count=0,
        ),
        WebhookEvent(
            repository_id=repo_b.id,
            delivery_id=uuid.uuid4(),
            event_type="pull_request",
            payload={"pull_request": {"title": "B retrying"}},
            status="retrying",
            retry_count=2,
        ),
        WebhookEvent(
            repository_id=repo_b.id,
            delivery_id=uuid.uuid4(),
            event_type="pull_request",
            payload={"pull_request": {"title": "B dlq"}},
            status="dlq",
            retry_count=3,
        ),
        WebhookEvent(
            repository_id=repo_b.id,
            delivery_id=uuid.uuid4(),
            event_type="pull_request",
            payload={"pull_request": {"title": "B failed"}},
            status="failed",
            retry_count=3,
        ),
    ])
    await db_session.commit()

    headers_a = {"Authorization": f"Bearer {create_session_token(str(tenant_a.id))}"}
    headers_b = {"Authorization": f"Bearer {create_session_token(str(tenant_b.id))}"}
    headers_empty = {"Authorization": f"Bearer {create_session_token(str(tenant_empty.id))}"}

    res_a = await client.get("/api/v1/dashboard/queue", headers=headers_a)
    assert res_a.status_code == 200
    data_a = res_a.json()
    assert data_a["scope"] == "tenant"
    assert data_a["pending_events"] == 2
    assert data_a["dlq_events"] == 1
    assert data_a["total_enqueued"] == 4
    assert data_a["total_processed"] == 1
    assert data_a["total_retries"] == 4
    assert data_a["queue_age_seconds"] < 30.0
    assert all(alert["severity"] != "CRITICAL" for alert in data_a["alerts"])
    assert "operational" in data_a
    assert "worker_id" in data_a["operational"]
    assert "pending_events" not in data_a["operational"]
    assert data_a["tenant_metrics"]["pending_events"] == 2
    assert data_a["tenant_metrics"]["dlq_events"] == 1

    res_b = await client.get("/api/v1/dashboard/queue", headers=headers_b)
    assert res_b.status_code == 200
    data_b = res_b.json()
    assert data_b["pending_events"] == 3
    assert data_b["dlq_events"] == 2
    assert data_b["total_enqueued"] == 5
    assert data_b["total_processed"] == 0
    assert data_b["total_retries"] == 8
    assert data_b["queue_age_seconds"] >= 190.0
    assert any(alert["severity"] == "CRITICAL" for alert in data_b["alerts"])

    res_empty = await client.get("/api/v1/dashboard/queue", headers=headers_empty)
    assert res_empty.status_code == 200
    data_empty = res_empty.json()
    assert data_empty["pending_events"] == 0
    assert data_empty["dlq_events"] == 0
    assert data_empty["total_enqueued"] == 0
    assert data_empty["total_processed"] == 0
    assert data_empty["total_retries"] == 0
    assert data_empty["queue_age_seconds"] == 0.0
    assert data_empty["alerts"] == []

    from sqlalchemy import delete
    await db_session.execute(
        delete(WebhookEvent).where(WebhookEvent.repository_id.in_([repo_a.id, repo_b.id]))
    )
    for obj in (repo_a, repo_b, tenant_a, tenant_b, tenant_empty):
        await db_session.delete(obj)
    await db_session.commit()


@pytest.mark.asyncio
async def test_worker_retry_backoff_does_not_block_healthy_events(monkeypatch):
    """Verifies that a failed event's retry backoff is offloaded so healthy events behind it run immediately."""
    queue = EventQueue()
    queue._is_redis_available = False
    queue.metrics["backend"] = "in_memory"

    processed: list[str] = []
    failing_id = str(uuid.uuid4())
    healthy_id = str(uuid.uuid4())

    async def mock_processor(event_id: str):
        processed.append(event_id)
        if event_id == failing_id:
            raise RuntimeError("Transient error on first event")

    import backend.app.services.event_processor as ep
    monkeypatch.setattr(ep, "process_webhook_event", mock_processor)

    await queue.enqueue(failing_id, str(uuid.uuid4()))
    await queue.enqueue(healthy_id, str(uuid.uuid4()))

    await queue.start_worker()
    assert queue.metrics["backend"] == "in_memory"
    try:
        # Healthy event must be processed well before the 1.5s retry backoff expires
        for _ in range(30):
            if healthy_id in processed:
                break
            await asyncio.sleep(0.02)
        assert failing_id in processed
        assert healthy_id in processed
    finally:
        await queue.stop_worker()


@pytest.mark.asyncio
async def test_recovery_scanner_reclaims_stranded_retrying_events(db_session: AsyncSession):
    """Verifies that events stranded in 'retrying' status (e.g. worker stopped mid-backoff) are reclaimed."""
    user = User(
        github_user_id=710007,
        github_username="retry_rec_user",
        github_access_token_encrypted=encrypt_token("tok_retry_rec"),
    )
    db_session.add(user)
    await db_session.flush()

    repo = Repository(
        user_id=user.id,
        github_repo_id=71000701,
        name="retry-rec-repo",
        owner="retry_rec_user",
        full_name="retry_rec_user/retry-rec-repo",
        is_active=True,
    )
    db_session.add(repo)
    await db_session.flush()

    ten_seconds_ago = datetime.now(timezone.utc) - timedelta(seconds=10)
    evt = WebhookEvent(
        repository_id=repo.id,
        delivery_id=uuid.uuid4(),
        event_type="issues",
        action="opened",
        payload={"action": "opened", "issue": {"number": 55, "title": "Stranded retrying bug"}},
        status="retrying",
        retry_count=1,
        created_at=ten_seconds_ago,
        updated_at=ten_seconds_ago,
    )
    db_session.add(evt)
    await db_session.commit()
    await db_session.refresh(evt)

    queue = EventQueue()
    recovered = await queue.recover_stranded_events()
    assert recovered >= 1

    await db_session.refresh(evt)
    assert evt.status == "completed"

    for obj in (evt, repo, user):
        await db_session.delete(obj)
    await db_session.commit()
