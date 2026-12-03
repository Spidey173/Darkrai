import hashlib
import hmac
import json
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from cryptography.fernet import Fernet
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import (
    DEV_FALLBACK_ENCRYPTION_KEY,
    DEV_FALLBACK_SECRET_KEY,
    DEV_FALLBACK_WEBHOOK_SECRET,
    Settings,
    settings,
)
from backend.app.main import app, lifespan
from backend.app.models.event import WebhookEvent
from backend.app.models.repository import Repository
from backend.app.models.user import User
from backend.app.services.encryption import encrypt_token
from backend.app.services.queue import event_queue
from backend.app.utils.jwt import create_session_token


def _sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


@pytest.mark.asyncio
async def test_connect_and_enable_repo_registers_global_webhook_secret(
    client: AsyncClient, db_session: AsyncSession
):
    user = User(
        github_user_id=900101,
        github_username="hookowner",
        github_access_token_encrypted=encrypt_token("mock_oauth_token_1"),
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)

    token = create_session_token(str(user.id))
    headers = {"Authorization": f"Bearer {token}"}

    with patch(
        "backend.app.services.github_client.GitHubClient.verify_repo_access",
        new_callable=AsyncMock,
        return_value={
            "id": 90010101,
            "name": "hook-repo",
            "owner": {"login": "hookowner"},
            "full_name": "hookowner/hook-repo",
            "permissions": {"admin": True, "push": True},
        },
    ):
        connect_res = await client.post(
            "/api/v1/repos/connect",
            json={
                "github_repo_id": 90010101,
                "name": "hook-repo",
                "owner": "hookowner",
                "full_name": "hookowner/hook-repo",
            },
            headers=headers,
        )
    assert connect_res.status_code == 201
    repo_id = connect_res.json()["id"]

    db_repo = (
        await db_session.execute(select(Repository).where(Repository.id == uuid.UUID(repo_id)))
    ).scalar_one()
    assert db_repo.webhook_secret_encrypted is None

    with patch(
        "backend.app.services.github_client.GitHubClient.create_webhook",
        new_callable=AsyncMock,
    ) as mock_create_hook:
        mock_create_hook.return_value = 554433
        enable_res = await client.post(f"/api/v1/repos/{repo_id}/enable", headers=headers)
        assert enable_res.status_code == 200
        assert enable_res.json()["is_active"] is True
        assert enable_res.json()["webhook_id"] == 554433

        mock_create_hook.assert_awaited_once_with(
            "mock_oauth_token_1",
            "hookowner",
            "hook-repo",
            settings.GITHUB_WEBHOOK_SECRET.strip(),
        )

    payload = {
        "action": "opened",
        "issue": {"number": 7, "title": "Webhook roundtrip"},
        "repository": {"full_name": "hookowner/hook-repo"},
    }
    raw_body = json.dumps(payload).encode("utf-8")
    valid_res = await client.post(
        "/api/v1/webhooks/github",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Event": "issues",
            "X-GitHub-Delivery": str(uuid.uuid4()),
            "X-Hub-Signature-256": _sign(raw_body, settings.GITHUB_WEBHOOK_SECRET),
        },
    )
    assert valid_res.status_code == 202

    invalid_res = await client.post(
        "/api/v1/webhooks/github",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Event": "issues",
            "X-GitHub-Delivery": str(uuid.uuid4()),
            "X-Hub-Signature-256": _sign(raw_body, "wrong_secret"),
        },
    )
    assert invalid_res.status_code == 401

    missing_sig_res = await client.post(
        "/api/v1/webhooks/github",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Event": "issues",
            "X-GitHub-Delivery": str(uuid.uuid4()),
        },
    )
    assert missing_sig_res.status_code == 422


@pytest.mark.asyncio
async def test_dlq_replay_tenant_isolation_and_validation(
    client: AsyncClient, db_session: AsyncSession
):
    user_a = User(
        github_user_id=900201,
        github_username="tenant_a",
        github_access_token_encrypted=encrypt_token("tok_a"),
    )
    user_b = User(
        github_user_id=900202,
        github_username="tenant_b",
        github_access_token_encrypted=encrypt_token("tok_b"),
    )
    user_no_repos = User(
        github_user_id=900203,
        github_username="tenant_empty",
        github_access_token_encrypted=encrypt_token("tok_empty"),
    )
    db_session.add_all([user_a, user_b, user_no_repos])
    await db_session.flush()

    repo_a = Repository(
        user_id=user_a.id,
        github_repo_id=90020101,
        name="repo-a",
        owner="tenant_a",
        full_name="tenant_a/repo-a",
        is_active=True,
    )
    repo_b = Repository(
        user_id=user_b.id,
        github_repo_id=90020201,
        name="repo-b",
        owner="tenant_b",
        full_name="tenant_b/repo-b",
        is_active=True,
    )
    db_session.add_all([repo_a, repo_b])
    await db_session.flush()

    evt_a_dlq = WebhookEvent(
        repository_id=repo_a.id,
        delivery_id=uuid.uuid4(),
        event_type="issues",
        payload={"issue": {"title": "A DLQ"}},
        status="dlq",
        retry_count=3,
    )
    evt_a_completed = WebhookEvent(
        repository_id=repo_a.id,
        delivery_id=uuid.uuid4(),
        event_type="issues",
        payload={"issue": {"title": "A Completed"}},
        status="completed",
        retry_count=0,
    )
    evt_b_dlq = WebhookEvent(
        repository_id=repo_b.id,
        delivery_id=uuid.uuid4(),
        event_type="issues",
        payload={"issue": {"title": "B DLQ"}},
        status="dlq",
        retry_count=3,
    )
    evt_b_failed = WebhookEvent(
        repository_id=repo_b.id,
        delivery_id=uuid.uuid4(),
        event_type="issues",
        payload={"issue": {"title": "B Failed"}},
        status="failed",
        retry_count=3,
    )
    db_session.add_all([evt_a_dlq, evt_a_completed, evt_b_dlq, evt_b_failed])
    await db_session.commit()

    headers_a = {"Authorization": f"Bearer {create_session_token(str(user_a.id))}"}
    headers_empty = {"Authorization": f"Bearer {create_session_token(str(user_no_repos.id))}"}

    bad_uuid_res = await client.post(
        "/api/v1/dashboard/dlq/replay",
        json={"event_ids": ["not-a-valid-uuid"]},
        headers=headers_a,
    )
    assert bad_uuid_res.status_code == 422

    too_many_res = await client.post(
        "/api/v1/dashboard/dlq/replay",
        json={"event_ids": [str(uuid.uuid4()) for _ in range(101)]},
        headers=headers_a,
    )
    assert too_many_res.status_code == 422

    empty_user_res = await client.post(
        "/api/v1/dashboard/dlq/replay", json={}, headers=headers_empty
    )
    assert empty_user_res.status_code == 200
    assert empty_user_res.json()["replayed_count"] == 0

    assert await event_queue.replay_dlq(repo_ids=[]) == 0

    empty_list_res = await client.post(
        "/api/v1/dashboard/dlq/replay",
        json={"event_ids": []},
        headers=headers_a,
    )
    assert empty_list_res.status_code == 200
    assert empty_list_res.json()["replayed_count"] == 0

    cross_tenant_res = await client.post(
        "/api/v1/dashboard/dlq/replay",
        json={"event_ids": [str(evt_b_dlq.id), str(evt_b_failed.id)]},
        headers=headers_a,
    )
    assert cross_tenant_res.status_code == 200
    assert cross_tenant_res.json()["replayed_count"] == 0

    await db_session.refresh(evt_b_dlq)
    await db_session.refresh(evt_b_failed)
    assert evt_b_dlq.status == "dlq"
    assert evt_b_failed.status == "failed"

    replay_a_res = await client.post(
        "/api/v1/dashboard/dlq/replay", json={}, headers=headers_a
    )
    assert replay_a_res.status_code == 200
    assert replay_a_res.json()["replayed_count"] == 1

    await db_session.refresh(evt_a_dlq)
    await db_session.refresh(evt_a_completed)
    await db_session.refresh(evt_b_dlq)
    assert evt_a_dlq.status == "pending"
    assert evt_a_completed.status == "completed"
    assert evt_b_dlq.status == "dlq"


@pytest.mark.asyncio
async def test_api_lifespan_worker_gating_and_production_create_all():
    orig_embedded = settings.RUN_EMBEDDED_WORKER
    orig_env = settings.APP_ENV
    orig_testing = settings.TESTING

    try:
        settings.RUN_EMBEDDED_WORKER = False
        settings.APP_ENV = "production"
        settings.TESTING = False

        with patch.object(event_queue, "start_worker", new_callable=AsyncMock) as mock_start, \
             patch.object(event_queue, "stop_worker", new_callable=AsyncMock) as mock_stop, \
             patch("backend.app.main.Base.metadata.create_all") as mock_create_all:
            async with lifespan(app):
                pass
            mock_start.assert_not_awaited()
            mock_stop.assert_not_awaited()
            mock_create_all.assert_not_called()

        settings.RUN_EMBEDDED_WORKER = True
        settings.APP_ENV = "testing"
        settings.TESTING = True

        with patch.object(event_queue, "start_worker", new_callable=AsyncMock) as mock_start, \
             patch.object(event_queue, "stop_worker", new_callable=AsyncMock) as mock_stop:
            async with lifespan(app):
                mock_start.assert_awaited_once()
            mock_stop.assert_awaited_once()
    finally:
        settings.RUN_EMBEDDED_WORKER = orig_embedded
        settings.APP_ENV = orig_env
        settings.TESTING = orig_testing


def test_production_rejects_dev_fallback_and_missing_secrets():
    valid_fernet = Fernet.generate_key().decode("utf-8")
    valid_secret = "prod_" + "x" * 40
    valid_webhook = "whsec_" + "y" * 24

    with pytest.raises(ValueError, match="SECRET_KEY is missing or using an insecure default"):
        Settings(
            APP_ENV="production",
            SECRET_KEY=DEV_FALLBACK_SECRET_KEY,
            ENCRYPTION_KEY=valid_fernet,
            GITHUB_WEBHOOK_SECRET=valid_webhook,
            _env_file=None,
        )

    with pytest.raises(ValueError, match="ENCRYPTION_KEY is missing or using an insecure default"):
        Settings(
            APP_ENV="production",
            SECRET_KEY=valid_secret,
            ENCRYPTION_KEY=DEV_FALLBACK_ENCRYPTION_KEY,
            GITHUB_WEBHOOK_SECRET=valid_webhook,
            _env_file=None,
        )

    with pytest.raises(ValueError, match="GITHUB_WEBHOOK_SECRET is missing or using an insecure default"):
        Settings(
            APP_ENV="production",
            SECRET_KEY=valid_secret,
            ENCRYPTION_KEY=valid_fernet,
            GITHUB_WEBHOOK_SECRET=DEV_FALLBACK_WEBHOOK_SECRET,
            _env_file=None,
        )

    with pytest.raises(ValueError, match="GITHUB_WEBHOOK_SECRET is missing or using an insecure default"):
        Settings(
            APP_ENV="production",
            SECRET_KEY=valid_secret,
            ENCRYPTION_KEY=valid_fernet,
            GITHUB_WEBHOOK_SECRET="",
            _env_file=None,
        )

    prod = Settings(
        APP_ENV="production",
        SECRET_KEY=valid_secret,
        ENCRYPTION_KEY=valid_fernet,
        GITHUB_WEBHOOK_SECRET=valid_webhook,
        _env_file=None,
    )
    assert prod.SECRET_KEY == valid_secret
    assert prod.ENCRYPTION_KEY == valid_fernet
    assert prod.GITHUB_WEBHOOK_SECRET == valid_webhook
    assert prod.RUN_EMBEDDED_WORKER is False
