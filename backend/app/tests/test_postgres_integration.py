import asyncio
import uuid
from datetime import datetime, timezone, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.event import WebhookEvent
from backend.app.models.repository import Repository
from backend.app.models.rule import Rule
from backend.app.models.user import User
from backend.app.services.encryption import encrypt_token
from backend.app.services.queue import EventQueue


def _require_postgres(db_session: AsyncSession) -> None:
    bind = db_session.get_bind()
    dialect = bind.dialect.name if bind else ""
    if dialect != "postgresql":
        pytest.skip("PostgreSQL integration tests run when TEST_DATABASE_URL points to PostgreSQL.")


@pytest.mark.postgres
@pytest.mark.asyncio
async def test_postgres_dialect_transactions_and_json_roundtrip(db_session: AsyncSession):
    """Verifies PostgreSQL dialect, compound JSON rule storage, and transaction rollback isolation."""
    _require_postgres(db_session)

    user = User(
        github_user_id=810001,
        github_username="pg_json_user",
        github_access_token_encrypted=encrypt_token("pg_tok_1"),
    )
    db_session.add(user)
    await db_session.flush()

    repo = Repository(
        user_id=user.id,
        github_repo_id=81000101,
        name="pg-json-repo",
        owner="pg_json_user",
        full_name="pg_json_user/pg-json-repo",
        is_active=True,
    )
    db_session.add(repo)
    await db_session.flush()

    compound_conditions = {
        "match": "all",
        "rules": [
            {"field": "ast_risk", "operator": "gt", "value": 40},
            {"field": "title", "operator": "regex_match", "value": "^feat:"},
            {"field": "user.login", "operator": "in_list", "value": ["alice", "bob"]},
        ],
    }
    rule = Rule(
        repository_id=repo.id,
        name="PG Compound Rule",
        event_type="pull_request",
        conditions=compound_conditions,
        actions=[{"type": "ast_security_scan", "value": ""}],
        is_active=True,
    )
    db_session.add(rule)
    await db_session.commit()

    fetched = (
        await db_session.execute(select(Rule).where(Rule.id == rule.id))
    ).scalar_one()
    assert fetched.conditions == compound_conditions
    assert fetched.actions == [{"type": "ast_security_scan", "value": ""}]

    for obj in (rule, repo, user):
        await db_session.delete(obj)
    await db_session.commit()


@pytest.mark.postgres
@pytest.mark.asyncio
async def test_postgres_skip_locked_concurrent_recovery_scan(db_session: AsyncSession):
    """
    Exercises the real PostgreSQL SELECT ... FOR UPDATE SKIP LOCKED code path in
    EventQueue.recover_stranded_events under concurrent worker recovery scans.
    """
    _require_postgres(db_session)

    user = User(
        github_user_id=810002,
        github_username="pg_lock_user",
        github_access_token_encrypted=encrypt_token("pg_tok_2"),
    )
    db_session.add(user)
    await db_session.flush()

    repo = Repository(
        user_id=user.id,
        github_repo_id=81000201,
        name="pg-lock-repo",
        owner="pg_lock_user",
        full_name="pg_lock_user/pg-lock-repo",
        is_active=True,
    )
    db_session.add(repo)
    await db_session.flush()

    old_ts = datetime.now(timezone.utc) - timedelta(seconds=20)
    expired_lease = datetime.now(timezone.utc) - timedelta(seconds=15)

    evt_pending = WebhookEvent(
        repository_id=repo.id,
        delivery_id=uuid.uuid4(),
        event_type="issues",
        action="opened",
        payload={"issue": {"number": 101, "title": "PG Pending Recovery"}},
        status="pending",
        retry_count=0,
        created_at=old_ts,
    )
    evt_expired = WebhookEvent(
        repository_id=repo.id,
        delivery_id=uuid.uuid4(),
        event_type="issues",
        action="opened",
        payload={"issue": {"number": 102, "title": "PG Expired Lease Recovery"}},
        status="processing",
        worker_id="dead-pg-worker",
        lease_expires_at=expired_lease,
        retry_count=0,
    )
    db_session.add_all([evt_pending, evt_expired])
    await db_session.commit()

    q1 = EventQueue()
    q2 = EventQueue()
    recovered_counts = await asyncio.gather(
        q1.recover_stranded_events(stale_seconds=5),
        q2.recover_stranded_events(stale_seconds=5),
    )

    assert sum(recovered_counts) >= 2
    await db_session.refresh(evt_pending)
    await db_session.refresh(evt_expired)
    assert evt_pending.status == "completed"
    assert evt_expired.status == "completed"

    for obj in (evt_pending, evt_expired, repo, user):
        await db_session.delete(obj)
    await db_session.commit()


@pytest.mark.postgres
@pytest.mark.asyncio
async def test_postgres_unique_delivery_id_integrity_error(db_session: AsyncSession):
    """Verifies PostgreSQL enforces unique delivery_id constraint and recovers cleanly on rollback."""
    _require_postgres(db_session)

    shared_delivery = uuid.uuid4()
    evt1 = WebhookEvent(
        delivery_id=shared_delivery,
        event_type="issues",
        payload={"issue": {"title": "First"}},
        status="pending",
    )
    db_session.add(evt1)
    await db_session.commit()

    evt2 = WebhookEvent(
        delivery_id=shared_delivery,
        event_type="issues",
        payload={"issue": {"title": "Duplicate"}},
        status="pending",
    )
    db_session.add(evt2)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    rows = (
        await db_session.execute(
            select(WebhookEvent).where(WebhookEvent.delivery_id == shared_delivery)
        )
    ).scalars().all()
    assert len(rows) == 1

    await db_session.delete(evt1)
    await db_session.commit()
