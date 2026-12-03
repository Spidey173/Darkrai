import os
import uuid
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, patch
import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, DEV_FALLBACK_SECRET_KEY, DEV_FALLBACK_ENCRYPTION_KEY
from backend.app.models.user import User
from backend.app.models.repository import Repository
from backend.app.models.event import WebhookEvent
from backend.app.services.encryption import encrypt_token, decrypt_token
from backend.app.services.event_processor import process_webhook_event
from backend.app.utils.jwt import create_session_token

def test_production_secret_validation_fail_fast():
    # 1. Production startup must fail if SECRET_KEY is missing or insecure default
    with pytest.raises(ValueError, match="SECRET_KEY is missing or using an insecure default"):
        Settings(
            APP_ENV="production",
            SECRET_KEY="",
            ENCRYPTION_KEY=DEV_FALLBACK_ENCRYPTION_KEY,
            _env_file=None
        )

    # 2. Production startup must fail if ENCRYPTION_KEY is missing or insecure default
    with pytest.raises(ValueError, match="ENCRYPTION_KEY is missing or using an insecure default"):
        Settings(
            APP_ENV="production",
            SECRET_KEY="a" * 32,
            ENCRYPTION_KEY="",
            _env_file=None
        )

    # 3. Development startup must seamlessly use safe fallbacks without failing
    dev_settings = Settings(
        APP_ENV="development",
        SECRET_KEY="",
        ENCRYPTION_KEY="",
        _env_file=None
    )
    assert dev_settings.SECRET_KEY == DEV_FALLBACK_SECRET_KEY
    assert dev_settings.ENCRYPTION_KEY == DEV_FALLBACK_ENCRYPTION_KEY

@pytest.mark.asyncio
async def test_repository_slack_credential_protection(client: AsyncClient, db_session: AsyncSession):
    # Setup authenticated user
    user = User(
        github_user_id=77777,
        github_username="secuser",
        github_access_token_encrypted=encrypt_token("tok")
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)

    token = create_session_token(str(user.id))
    headers = {"Authorization": f"Bearer {token}"}

    # Connect repository with sensitive Slack Webhook
    secret_slack_url = "https://hooks.slack.com/services/T00/B00/SECRET_WEBHOOK_KEY"
    connect_payload = {
        "github_repo_id": 999111,
        "name": "secure-repo",
        "owner": "secuser",
        "full_name": "secuser/secure-repo",
        "slack_webhook_url": secret_slack_url
    }

    with patch(
        "backend.app.services.github_client.GitHubClient.verify_repo_access",
        new_callable=AsyncMock,
        return_value={
            "id": 999111,
            "name": "secure-repo",
            "owner": {"login": "secuser"},
            "full_name": "secuser/secure-repo",
            "permissions": {"admin": True, "push": True},
        },
    ):
        res = await client.post("/api/v1/repos/connect", json=connect_payload, headers=headers)
    assert res.status_code == 201
    repo_data = res.json()

    # Verify secret plaintext URL is NEVER returned or exposed in response
    assert "slack_webhook_url" not in repo_data
    assert repo_data["has_slack_webhook"] is True
    repo_id = repo_data["id"]

    # Verify DB has stored encrypted value
    db_repo = (await db_session.execute(select(Repository).where(Repository.id == uuid.UUID(repo_id)))).scalar_one()
    assert db_repo.slack_webhook_url_encrypted != secret_slack_url
    assert decrypt_token(db_repo.slack_webhook_url_encrypted) == secret_slack_url

    # Test listing connected repos also never exposes the decrypted URL
    list_res = await client.get("/api/v1/repos", headers=headers)
    assert list_res.status_code == 200
    found = [r for r in list_res.json() if r["id"] == repo_id][0]
    assert found["has_slack_webhook"] is True
    assert "slack_webhook_url" not in found

    # Test rotating the credential via PATCH /api/v1/repos/{id}/slack-webhook
    new_slack_url = "https://hooks.slack.com/services/T99/B99/NEW_ROTATED_KEY"
    patch_res = await client.patch(
        f"/api/v1/repos/{repo_id}/slack-webhook",
        json={"slack_webhook_url": new_slack_url},
        headers=headers
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["has_slack_webhook"] is True
    assert "slack_webhook_url" not in patch_res.json()

    await db_session.refresh(db_repo)
    assert decrypt_token(db_repo.slack_webhook_url_encrypted) == new_slack_url

    # Test clearing the credential
    clear_res = await client.patch(
        f"/api/v1/repos/{repo_id}/slack-webhook",
        json={"slack_webhook_url": None},
        headers=headers
    )
    assert clear_res.status_code == 200
    assert clear_res.json()["has_slack_webhook"] is False
    assert "slack_webhook_url" not in clear_res.json()

    await db_session.refresh(db_repo)
    assert db_repo.slack_webhook_url_encrypted is None

@pytest.mark.asyncio
async def test_atomic_event_claiming_prevents_duplicate_processing(db_session: AsyncSession):
    user = User(
        github_user_id=66666,
        github_username="claimuser",
        github_access_token_encrypted=encrypt_token("tok")
    )
    db_session.add(user)
    await db_session.flush()

    repo = Repository(
        user_id=user.id,
        github_repo_id=55555,
        name="claim-repo",
        owner="claimuser",
        full_name="claimuser/claim-repo",
        is_active=True,
        webhook_secret_encrypted=encrypt_token("sec")
    )
    db_session.add(repo)
    await db_session.flush()

    evt = WebhookEvent(
        repository_id=repo.id,
        delivery_id=uuid.uuid4(),
        event_type="issues",
        action="opened",
        payload={"action": "opened", "issue": {"number": 1, "title": "Test"}},
        status="processing",  # Already claimed by another worker
        retry_count=0
    )
    db_session.add(evt)
    await db_session.commit()
    await db_session.refresh(evt)

    # Calling process_webhook_event on an already processing event must skip safely without raising
    await process_webhook_event(event_id=str(evt.id), db=db_session)
    await db_session.refresh(evt)
    # Status remains processing, was not re-claimed
    assert evt.status == "processing"

@pytest.mark.asyncio
async def test_recovery_scanner_processes_stranded_pending_events(db_session: AsyncSession):
    user = User(
        github_user_id=10101,
        github_username="recuser",
        github_access_token_encrypted=encrypt_token("tok")
    )
    db_session.add(user)
    await db_session.flush()

    repo = Repository(
        user_id=user.id,
        github_repo_id=20202,
        name="rec-repo",
        owner="recuser",
        full_name="recuser/rec-repo",
        is_active=True,
        webhook_secret_encrypted=encrypt_token("sec")
    )
    db_session.add(repo)
    await db_session.flush()

    # Stranded pending event created 10 seconds ago (never enqueued due to simulated crash)
    ten_seconds_ago = datetime.now(timezone.utc) - timedelta(seconds=10)
    evt = WebhookEvent(
        repository_id=repo.id,
        delivery_id=uuid.uuid4(),
        event_type="issues",
        action="opened",
        payload={"action": "opened", "issue": {"number": 99, "title": "Recovered Bug"}},
        status="pending",
        retry_count=0,
        created_at=ten_seconds_ago
    )
    db_session.add(evt)
    await db_session.commit()
    await db_session.refresh(evt)

    # Trigger recovery scan
    from backend.app.services.queue import event_queue
    recovered = await event_queue.recover_stranded_events()
    assert recovered >= 1

    await db_session.refresh(evt)
    assert evt.status == "completed"

@pytest.mark.asyncio
async def test_recovery_scanner_detects_worker_lease_expiration_and_dlq(db_session: AsyncSession):
    user = User(
        github_user_id=30303,
        github_username="leaseuser",
        github_access_token_encrypted=encrypt_token("tok")
    )
    db_session.add(user)
    await db_session.flush()

    repo = Repository(
        user_id=user.id,
        github_repo_id=40404,
        name="lease-repo",
        owner="leaseuser",
        full_name="leaseuser/lease-repo",
        is_active=True,
        webhook_secret_encrypted=encrypt_token("sec")
    )
    db_session.add(repo)
    await db_session.flush()

    # Event stranded in 'processing' whose worker died over 300s ago, with max retries exceeded
    stale_time = datetime.now(timezone.utc) - timedelta(seconds=350)
    evt = WebhookEvent(
        repository_id=repo.id,
        delivery_id=uuid.uuid4(),
        event_type="issues",
        action="opened",
        payload={"action": "opened", "issue": {"number": 100, "title": "Dead Worker Event"}},
        status="processing",
        retry_count=3,  # Max retries
        updated_at=stale_time
    )
    db_session.add(evt)
    await db_session.commit()
    await db_session.refresh(evt)

    from backend.app.services.queue import event_queue
    await event_queue.recover_stranded_events(stale_seconds=300)

    await db_session.refresh(evt)
    assert evt.status in ("failed", "dlq")
    assert "lease expired" in evt.error_message

def test_env_files_not_tracked_and_examples_clean():
    """Verifies that .env.example files exist with safe placeholders and no duplicate backend/.env.example."""
    from pathlib import Path
    root_dir = Path(__file__).resolve().parent.parent.parent.parent
    
    # Check example files exist (single canonical root .env.example + frontend/.env.example)
    root_example = root_dir / ".env.example"
    backend_example = root_dir / "backend" / ".env.example"
    frontend_example = root_dir / "frontend" / ".env.example"
    
    assert root_example.exists(), ".env.example must exist at repository root"
    assert not backend_example.exists(), "backend/.env.example should not duplicate root .env.example"
    assert frontend_example.exists(), "frontend/.env.example must exist"

    # Verify placeholder cleanliness in root .env.example
    content = root_example.read_text()
    assert 'SECRET_KEY=""' in content
    assert 'ENCRYPTION_KEY=""' in content
    assert "your_github_client_secret" in content
    assert "your_github_webhook_secret" in content
    # Ensure no real secret values appear in example files
    assert "ghp_" not in content
    assert "AKIA" not in content
    assert "darkrai_webhook_sec_" not in content

def test_docker_and_compose_configuration():
    """Verifies that non-root multi-stage Dockerfile and full docker-compose exist with required services."""
    from pathlib import Path
    root_dir = Path(__file__).resolve().parent.parent.parent.parent

    dockerfile = root_dir / "Dockerfile"
    root_dockerignore = root_dir / ".dockerignore"
    frontend_dockerfile = root_dir / "frontend" / "Dockerfile"
    compose_file = root_dir / "docker-compose.yml"
    lockfile = root_dir / "backend" / "requirements.lock"
    dev_reqs = root_dir / "backend" / "requirements-dev.txt"

    assert dockerfile.exists(), "Dockerfile must exist"
    assert root_dockerignore.exists(), "Root .dockerignore must exist"
    assert frontend_dockerfile.exists(), "frontend/Dockerfile must exist"
    assert compose_file.exists(), "docker-compose.yml must exist"
    assert lockfile.exists(), "backend/requirements.lock must exist"
    assert dev_reqs.exists(), "backend/requirements-dev.txt must exist"

    di_text = root_dockerignore.read_text()
    for ignored in (".git", ".env", "backend/.env", "frontend/node_modules", ".venv", ".coverage", "Demo"):
        assert ignored in di_text, f".dockerignore must exclude {ignored}"

    lock_text = lockfile.read_text()
    assert "pytest" not in lock_text, "pytest test packages must live in requirements-dev.txt, not runtime lockfile"
    assert "pytest" in dev_reqs.read_text()

    df_text = dockerfile.read_text()
    assert "AS builder" in df_text, "Dockerfile must use multi-stage build"
    assert "USER darkrai" in df_text, "Dockerfile must run as non-root user"
    assert "HEALTHCHECK" in df_text, "Dockerfile must include container healthcheck"

    compose_text = compose_file.read_text()
    for svc in ("api:", "worker:", "frontend:", "redis:", "postgres:"):
        assert svc in compose_text, f"docker-compose must define service {svc}"

def test_pyjwt_session_token_flow():
    """Verifies that PyJWT generates and decodes valid session tokens with expiration handling."""
    from backend.app.utils.jwt import create_session_token, decode_session_token
    test_user_id = str(uuid.uuid4())
    token = create_session_token(test_user_id)
    assert isinstance(token, str)

    decoded = decode_session_token(token)
    assert decoded == test_user_id

    # Test expired token
    expired_token = create_session_token(test_user_id, expires_delta=timedelta(seconds=-10))
    assert decode_session_token(expired_token) is None

@pytest.mark.asyncio
async def test_recovery_scan_supports_skip_locked_clause(db_session: AsyncSession):
    """Verifies that recover_stranded_events executes cleanly with dialect-aware locking."""
    from backend.app.services.queue import event_queue
    # Calling recovery scan on test SQLite database executes without throwing syntax error
    recovered_count = await event_queue.recover_stranded_events(stale_seconds=300)
    assert isinstance(recovered_count, int)

@pytest.mark.asyncio
async def test_fork_pr_fetches_file_from_head_repository(db_session: AsyncSession):
    """Verifies that PR processing resolves head_owner and head_name from fork pull requests."""
    from backend.app.models.event import WebhookEvent
    from backend.app.models.repository import Repository
    from backend.app.models.user import User
    from backend.app.services.event_processor import _process_core
    from unittest.mock import AsyncMock, patch

    mock_user = User(
        github_user_id=88123,
        github_username="baseuser",
        github_access_token_encrypted=encrypt_token("ghp_fake_token")
    )
    db_session.add(mock_user)
    await db_session.flush()

    mock_repo = Repository(
        user_id=mock_user.id,
        github_repo_id=77123,
        owner="baseowner",
        name="baserepo",
        full_name="baseowner/baserepo",
        is_active=True
    )
    db_session.add(mock_repo)
    await db_session.flush()

    fork_pr_payload = {
        "action": "opened",
        "pull_request": {
            "number": 99,
            "title": "Fix something from fork",
            "body": "PR description",
            "head": {
                "sha": "forksha123",
                "repo": {
                    "owner": {"login": "forkcontributor"},
                    "name": "forked-repo"
                }
            }
        }
    }
    mock_event = WebhookEvent(
        repository_id=mock_repo.id,
        event_type="pull_request",
        action="opened",
        payload=fork_pr_payload,
        status="pending",
        delivery_id=uuid.uuid4()
    )
    db_session.add(mock_event)
    await db_session.commit()

    with patch("backend.app.services.github_client.GitHubClient.fetch_pull_request_files", new_callable=AsyncMock) as mock_pr_files, \
         patch("backend.app.services.github_client.GitHubClient.fetch_file_content", new_callable=AsyncMock) as mock_fetch_content, \
         patch("backend.app.services.github_client.GitHubClient.fetch_pull_request_diff", new_callable=AsyncMock) as mock_diff:

        mock_pr_files.return_value = [
            {"filename": "app/auth.py", "status": "modified", "patch": "@@ -1,1 +1,2 @@\n+print('test')\n"}
        ]
        mock_fetch_content.return_value = "print('test')\n"
        mock_diff.return_value = ""

        await _process_core(db_session, str(mock_event.id), event=None, repository=mock_repo, owner_user=mock_user)

        # Assert file content was fetched from fork owner & fork repo at fork head sha
        mock_fetch_content.assert_called_once_with(
            "ghp_fake_token",
            "forkcontributor",
            "forked-repo",
            "app/auth.py",
            ref="forksha123"
        )
