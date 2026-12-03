import uuid
from unittest.mock import AsyncMock, patch

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException, status
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.v1.endpoints.auth import STATE_COOKIE_NAME, generate_oauth_state
from backend.app.core.config import settings
from backend.app.models.event import WebhookEvent
from backend.app.models.repository import Repository
from backend.app.models.user import User
from backend.app.scripts.rotate_encryption_key import rotate_encryption_keys
from backend.app.services.encryption import encrypt_token
from backend.app.services.event_processor import render_slack_template
from backend.app.utils.jwt import create_session_token


@pytest.mark.asyncio
async def test_rotate_encryption_keys_dry_run_commit_idempotency_and_rollback(
    db_session: AsyncSession,
):
    import backend.app.db.session as db_session_module

    old_key = settings.ENCRYPTION_KEY
    new_key = Fernet.generate_key().decode("utf-8")
    wrong_key = Fernet.generate_key().decode("utf-8")

    old_f = Fernet(old_key.encode("utf-8"))
    new_f = Fernet(new_key.encode("utf-8"))

    slack_url = "/".join(["https://hooks.slack.com", "services", "T00", "B00", "ROTATION_TEST_KEY"])
    user = User(
        github_user_id=950001,
        github_username="rot_user",
        github_access_token_encrypted=old_f.encrypt(b"access_val_1").decode("utf-8"),
        github_refresh_token_encrypted=old_f.encrypt(b"refresh_val_1").decode("utf-8"),
    )
    db_session.add(user)
    await db_session.flush()

    repo = Repository(
        user_id=user.id,
        github_repo_id=95000101,
        name="rot-repo",
        owner="rot_user",
        full_name="rot_user/rot-repo",
        is_active=True,
        slack_webhook_url_encrypted=old_f.encrypt(slack_url.encode("utf-8")).decode("utf-8"),
    )
    db_session.add(repo)
    await db_session.commit()

    with pytest.raises(ValueError, match="different"):
        await rotate_encryption_keys(old_key, old_key, session_factory=db_session_module.async_session_maker)
    with pytest.raises(ValueError, match="not a valid Fernet key"):
        await rotate_encryption_keys("bad_key", new_key, session_factory=db_session_module.async_session_maker)

    with pytest.raises(ValueError, match="Failed to decrypt"):
        await rotate_encryption_keys(wrong_key, new_key, session_factory=db_session_module.async_session_maker)

    await db_session.refresh(user)
    assert old_f.decrypt(user.github_access_token_encrypted.encode("utf-8")) == b"access_val_1"

    dry_stats = await rotate_encryption_keys(
        old_key, new_key, dry_run=True, session_factory=db_session_module.async_session_maker
    )
    assert dry_stats["fields_rotated"] >= 3
    await db_session.refresh(user)
    assert old_f.decrypt(user.github_access_token_encrypted.encode("utf-8")) == b"access_val_1"

    commit_stats = await rotate_encryption_keys(
        old_key, new_key, dry_run=False, session_factory=db_session_module.async_session_maker
    )
    assert commit_stats["fields_rotated"] >= 3

    await db_session.refresh(user)
    await db_session.refresh(repo)
    assert new_f.decrypt(user.github_access_token_encrypted.encode("utf-8")) == b"access_val_1"
    assert new_f.decrypt(user.github_refresh_token_encrypted.encode("utf-8")) == b"refresh_val_1"
    assert new_f.decrypt(repo.slack_webhook_url_encrypted.encode("utf-8")).decode("utf-8") == slack_url

    rerun_stats = await rotate_encryption_keys(
        old_key, new_key, dry_run=False, session_factory=db_session_module.async_session_maker
    )
    assert rerun_stats["fields_rotated"] == 0
    assert rerun_stats["fields_already_rotated"] >= 3

    # Rotate back to old_key so remaining tests using settings.ENCRYPTION_KEY see valid ciphertexts
    await rotate_encryption_keys(
        new_key, old_key, dry_run=False, session_factory=db_session_module.async_session_maker
    )


def test_render_slack_template_handles_valid_unknown_escaped_and_missing_values():
    assert (
        render_slack_template("PR #{number} in {repo}: {title}", number=42, title="Fix bug", repo="acme/app")
        == "PR #42 in acme/app: Fix bug"
    )
    assert (
        render_slack_template("Alert {unknown} {extra_field} in {repo}", number=1, title="T", repo="acme/app")
        == "Alert {unknown} {extra_field} in acme/app"
    )
    assert (
        render_slack_template("{{literal}} {unclosed {number}", number=7, title="T", repo="acme/app")
        == "{{literal}} {unclosed 7"
    )
    assert (
        render_slack_template("Item #{number} {title} {repo}", number=None, title=None, repo=None)
        == "Item #  "
    )


@pytest.mark.asyncio
async def test_dashboard_stats_counts_both_failed_and_dlq_with_tenant_isolation(
    client: AsyncClient, db_session: AsyncSession
):
    user1 = User(
        github_user_id=950301,
        github_username="stats_u1",
        github_access_token_encrypted=encrypt_token("tok_s1"),
    )
    user2 = User(
        github_user_id=950302,
        github_username="stats_u2",
        github_access_token_encrypted=encrypt_token("tok_s2"),
    )
    db_session.add_all([user1, user2])
    await db_session.flush()

    repo1 = Repository(
        user_id=user1.id,
        github_repo_id=95030101,
        name="stats-r1",
        owner="stats_u1",
        full_name="stats_u1/stats-r1",
        is_active=True,
    )
    repo2 = Repository(
        user_id=user2.id,
        github_repo_id=95030201,
        name="stats-r2",
        owner="stats_u2",
        full_name="stats_u2/stats-r2",
        is_active=True,
    )
    db_session.add_all([repo1, repo2])
    await db_session.flush()

    db_session.add_all([
        WebhookEvent(repository_id=repo1.id, delivery_id=uuid.uuid4(), event_type="issues", payload={}, status="completed"),
        WebhookEvent(repository_id=repo1.id, delivery_id=uuid.uuid4(), event_type="issues", payload={}, status="failed"),
        WebhookEvent(repository_id=repo1.id, delivery_id=uuid.uuid4(), event_type="issues", payload={}, status="dlq"),
        WebhookEvent(repository_id=repo1.id, delivery_id=uuid.uuid4(), event_type="issues", payload={}, status="pending"),
        WebhookEvent(repository_id=repo2.id, delivery_id=uuid.uuid4(), event_type="issues", payload={}, status="dlq"),
    ])
    await db_session.commit()

    headers = {"Authorization": f"Bearer {create_session_token(str(user1.id))}"}
    res = await client.get("/api/v1/dashboard/stats", headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert data["total_events"] == 4
    assert data["successful_events"] == 1
    assert data["failed_events"] == 2
    assert data["active_repositories"] == 1


@pytest.mark.asyncio
async def test_github_oauth_callback_requires_matching_state_cookie(client: AsyncClient):
    valid_state = generate_oauth_state(settings.SECRET_KEY)
    other_state = generate_oauth_state(settings.SECRET_KEY)

    client.cookies.clear()
    res_missing = await client.get(
        f"/api/v1/auth/github/callback?code=abc&state={valid_state}",
        follow_redirects=False,
    )
    assert res_missing.status_code == 400
    assert "missing or mismatched state cookie" in res_missing.json()["detail"].lower()

    client.cookies.set(STATE_COOKIE_NAME, other_state)
    res_mismatch = await client.get(
        f"/api/v1/auth/github/callback?code=abc&state={valid_state}",
        follow_redirects=False,
    )
    assert res_mismatch.status_code == 400
    assert "missing or mismatched state cookie" in res_mismatch.json()["detail"].lower()

    client.cookies.set(STATE_COOKIE_NAME, valid_state)
    with patch(
        "backend.app.services.github_auth.GitHubAuthService.exchange_code_for_token",
        new_callable=AsyncMock,
        return_value={"access_token": "oauth_tok_ok"},
    ), patch(
        "backend.app.services.github_auth.GitHubAuthService.get_user_profile",
        new_callable=AsyncMock,
        return_value={"id": 950601, "login": "oauth_ok_user", "avatar_url": None},
    ), patch(
        "backend.app.services.github_auth.GitHubAuthService.get_primary_email",
        new_callable=AsyncMock,
        return_value="oauth@example.com",
    ):
        res_ok = await client.get(
            f"/api/v1/auth/github/callback?code=abc&state={valid_state}",
            follow_redirects=False,
        )
        assert res_ok.status_code == 307
        set_cookie_headers = res_ok.headers.get_list("set-cookie")
        assert any("session_token=" in h for h in set_cookie_headers)
        assert any(f"{STATE_COOKIE_NAME}=" in h and "Max-Age=0" in h for h in set_cookie_headers)

    client.cookies.clear()


@pytest.mark.asyncio
async def test_get_current_user_rejects_query_param_jwt_and_accepts_header_or_cookie(
    client: AsyncClient, db_session: AsyncSession
):
    user = User(
        github_user_id=950602,
        github_username="jwt_check_user",
        github_access_token_encrypted=encrypt_token("tok_jwt"),
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)

    token = create_session_token(str(user.id))
    client.cookies.clear()

    res_query = await client.get(f"/api/v1/auth/me?token={token}")
    assert res_query.status_code == 401

    res_header = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert res_header.status_code == 200
    assert res_header.json()["github_username"] == "jwt_check_user"

    client.cookies.set("session_token", token)
    res_cookie = await client.get("/api/v1/auth/me")
    assert res_cookie.status_code == 200
    assert res_cookie.json()["github_username"] == "jwt_check_user"
    client.cookies.clear()


@pytest.mark.asyncio
async def test_repos_endpoints_preserve_github_http_exceptions(
    client: AsyncClient, db_session: AsyncSession
):
    user = User(
        github_user_id=950603,
        github_username="httpexc_user",
        github_access_token_encrypted=encrypt_token("tok_httpexc"),
    )
    db_session.add(user)
    await db_session.flush()

    repo = Repository(
        user_id=user.id,
        github_repo_id=95060301,
        name="exc-repo",
        owner="httpexc_user",
        full_name="httpexc_user/exc-repo",
        is_active=False,
    )
    db_session.add(repo)
    await db_session.commit()

    headers = {"Authorization": f"Bearer {create_session_token(str(user.id))}"}

    with patch(
        "backend.app.services.github_client.GitHubClient.list_user_repos",
        new_callable=AsyncMock,
        side_effect=HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="GitHub rate limit"),
    ):
        res_list = await client.get("/api/v1/repos/github", headers=headers)
        assert res_list.status_code == 403
        assert res_list.json()["detail"] == "GitHub rate limit"

    with patch(
        "backend.app.services.github_client.GitHubClient.create_webhook",
        new_callable=AsyncMock,
        side_effect=HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Hook invalid"),
    ):
        res_enable = await client.post(f"/api/v1/repos/{repo.id}/enable", headers=headers)
        assert res_enable.status_code == 422
        assert res_enable.json()["detail"] == "Hook invalid"

    with patch(
        "backend.app.services.github_client.GitHubClient.create_webhook",
        new_callable=AsyncMock,
        side_effect=RuntimeError("internal-secret-stack-detail"),
    ):
        res_502 = await client.post(f"/api/v1/repos/{repo.id}/enable", headers=headers)
        assert res_502.status_code == 502
        assert "internal-secret-stack-detail" not in res_502.json()["detail"]


# =====================================================================
# Multi-File AST Aggregation & Label Error Logging Regression Tests
# =====================================================================


@pytest.mark.asyncio
async def test_build_ast_context_uses_consistent_score_findings_across_files():
    from backend.app.services.ast_reviewer import ASTSecurityLinter
    from backend.app.services.event_processor import _build_ast_context, _execute_ast_security_scan

    # 1. Empty reports -> empty context
    assert _build_ast_context([], "", 1) == {}

    # 2. Multi-file LOW and MEDIUM findings must remain is_safe=True and NOT trigger security:alert
    low_report = ASTSecurityLinter.analyze_code("from math import *\nx = 1\n", filename="a.py")
    med_report = ASTSecurityLinter.analyze_code("import tempfile\ntempfile.mktemp()\n", filename="b.py")
    ctx_safe = _build_ast_context([low_report, med_report], "", 10)
    assert ctx_safe["is_safe"] is True
    assert ctx_safe["ast_risk"] == 15  # LOW(5) + MEDIUM(10)
    assert ctx_safe["findings_count"] == 2
    assert ctx_safe["ast_report"].is_safe is True

    repo = Repository(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        github_repo_id=950901,
        name="ast-agg-repo",
        owner="aggowner",
        full_name="aggowner/ast-agg-repo",
        is_active=True,
    )
    evt = WebhookEvent(
        id=uuid.uuid4(),
        delivery_id=uuid.uuid4(),
        event_type="pull_request",
        payload={},
        status="processing",
    )

    with patch(
        "backend.app.services.github_client.GitHubClient.add_comment_to_issue",
        new_callable=AsyncMock,
    ) as mock_comment, patch(
        "backend.app.services.github_client.GitHubClient.add_label_to_issue",
        new_callable=AsyncMock,
    ) as mock_label:
        await _execute_ast_security_scan(
            ctx_safe, "", 10, "tok", repo, "<!-- m -->", evt, str(repo.user_id)
        )
        mock_comment.assert_not_awaited()
        mock_label.assert_not_awaited()

    # 3. Adding a HIGH/CRITICAL finding flips is_safe=False and triggers warning + security:alert
    crit_report = ASTSecurityLinter.analyze_code("import os\nos.system(cmd)\n", filename="c.py")
    ctx_unsafe = _build_ast_context([low_report, crit_report], "", 10)
    assert ctx_unsafe["is_safe"] is False
    assert ctx_unsafe["ast_risk"] == 45  # LOW(5) + CRITICAL(40)
    assert ctx_unsafe["findings_count"] == 2

    with patch(
        "backend.app.services.github_client.GitHubClient.add_comment_to_issue",
        new_callable=AsyncMock,
    ) as mock_comment, patch(
        "backend.app.services.github_client.GitHubClient.add_label_to_issue",
        new_callable=AsyncMock,
    ) as mock_label:
        await _execute_ast_security_scan(
            ctx_unsafe, "", 10, "tok", repo, "<!-- m -->", evt, str(repo.user_id)
        )
        mock_comment.assert_awaited_once()
        mock_label.assert_awaited_once_with("tok", "aggowner", "ast-agg-repo", 10, "security:alert")


@pytest.mark.asyncio
async def test_label_failures_logged_without_crashing_ai_review_or_semantic_labeling(caplog):
    from backend.app.services.event_processor import (
        _execute_ai_pr_review,
        _execute_auto_label_semantic,
    )

    repo = Repository(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        github_repo_id=950902,
        name="lbl-repo",
        owner="lblowner",
        full_name="lblowner/lbl-repo",
        is_active=True,
    )
    evt = WebhookEvent(
        id=uuid.uuid4(),
        delivery_id=uuid.uuid4(),
        event_type="pull_request",
        payload={},
        status="processing",
    )

    with caplog.at_level("WARNING", logger="app.services.event_processor"), patch(
        "backend.app.services.github_client.GitHubClient.add_comment_to_issue",
        new_callable=AsyncMock,
    ), patch(
        "backend.app.services.github_client.GitHubClient.add_label_to_issue",
        new_callable=AsyncMock,
        side_effect=HTTPException(status_code=403, detail="Forbidden"),
    ):
        ai_details = await _execute_ai_pr_review(
            "feat: add auth helper", "Body", "def helper():\n    return 1\n",
            5, "secret_token_never_logged", repo, "<!-- m -->", evt, str(repo.user_id)
        )
        assert ai_details["suggested_labels"]
        assert "Failed to apply AI review label" in caplog.text
        assert "lblowner/lbl-repo#5" in caplog.text
        assert "secret_token_never_logged" not in caplog.text

        sem_details = await _execute_auto_label_semantic(
            "feat: add auth helper", "Body", "def helper():\n    return 1\n",
            5, "secret_token_never_logged", repo, evt, str(repo.user_id)
        )
        assert sem_details["labels"]
        assert sem_details["_action_failed"] is True
        assert "Failed to apply semantic label" in caplog.text
        assert "secret_token_never_logged" not in caplog.text


@pytest.mark.asyncio
async def test_github_api_errors_record_failed_action_log(db_session: AsyncSession):
    """
    Verifies that GitHub API 403/500 errors during AST security scan, AI PR review,
    or semantic auto-labeling record ActionLog.status == 'failed' with error details.
    """
    from sqlalchemy import select
    from backend.app.models.action_log import ActionLog
    from backend.app.models.rule import Rule
    from backend.app.services.event_processor import _process_core

    user = User(
        github_user_id=950999,
        github_username="gherr_user",
        github_access_token_encrypted=encrypt_token("tok_gherr"),
    )
    db_session.add(user)
    await db_session.flush()

    repo = Repository(
        user_id=user.id,
        github_repo_id=95099901,
        name="gherr-repo",
        owner="gherr_user",
        full_name="gherr_user/gherr-repo",
        is_active=True,
    )
    db_session.add(repo)
    await db_session.flush()

    rule = Rule(
        repository_id=repo.id,
        name="Full PR Pipeline",
        event_type="pull_request",
        conditions={},
        actions=[
            {"type": "ast_security_scan", "value": ""},
            {"type": "ai_pr_review", "value": ""},
            {"type": "auto_label_semantic", "value": ""},
        ],
        is_active=True,
    )
    db_session.add(rule)
    await db_session.flush()

    evt = WebhookEvent(
        repository_id=repo.id,
        delivery_id=uuid.uuid4(),
        event_type="pull_request",
        action="opened",
        payload={
            "action": "opened",
            "pull_request": {
                "number": 42,
                "title": "feat: add risky helper",
                "body": "import os\nos.system(user_input)\n",
                "head": {"sha": "abc123", "repo": None},
            },
        },
        status="pending",
    )
    db_session.add(evt)
    await db_session.commit()

    with patch(
        "backend.app.services.github_client.GitHubClient.fetch_pull_request_files",
        new_callable=AsyncMock,
        return_value=[],
    ), patch(
        "backend.app.services.github_client.GitHubClient.fetch_pull_request_diff",
        new_callable=AsyncMock,
        return_value="",
    ), patch(
        "backend.app.services.github_client.GitHubClient.add_comment_to_issue",
        new_callable=AsyncMock,
        side_effect=HTTPException(status_code=403, detail="GitHub comment forbidden"),
    ), patch(
        "backend.app.services.github_client.GitHubClient.add_label_to_issue",
        new_callable=AsyncMock,
        side_effect=HTTPException(status_code=500, detail="GitHub label error"),
    ):
        await _process_core(db_session, str(evt.id), event=None, repository=repo, owner_user=user)

    logs = (
        await db_session.execute(
            select(ActionLog).where(ActionLog.webhook_event_id == evt.id)
        )
    ).scalars().all()
    assert len(logs) == 3
    for log in logs:
        assert log.status == "failed"
        assert "error" in log.details


@pytest.mark.asyncio
async def test_is_dev_cookie_local_env_and_ws_rejects_query_token(
    client: AsyncClient, db_session: AsyncSession
):
    """
    Verifies Settings.is_dev treats 'local' as dev (cookies Secure=False)
    and get_current_user_ws ignores ?token= query parameter fallback.
    """
    from cryptography.fernet import Fernet
    from starlette.requests import HTTPConnection
    from backend.app.api.deps import get_current_user_ws
    from backend.app.core.config import Settings, settings

    local_settings = Settings(APP_ENV="local", _env_file=None)
    assert local_settings.is_dev is True
    prod_settings = Settings(
        APP_ENV="production",
        SECRET_KEY="p" * 40,
        ENCRYPTION_KEY=Fernet.generate_key().decode("utf-8"),
        GITHUB_WEBHOOK_SECRET="w" * 24,
        _env_file=None,
    )
    assert prod_settings.is_dev is False

    orig_env = settings.APP_ENV
    try:
        settings.APP_ENV = "local"
        res_login = await client.get("/api/v1/auth/github/login", follow_redirects=False)
        assert res_login.status_code == 307
        set_cookie = "; ".join(res_login.headers.get_list("set-cookie"))
        assert "oauth_state=" in set_cookie
        assert "; secure" not in set_cookie.lower()
    finally:
        settings.APP_ENV = orig_env

    user = User(
        github_user_id=950998,
        github_username="ws_cookie_only",
        github_access_token_encrypted=encrypt_token("tok_ws"),
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    token = create_session_token(str(user.id))

    scope = {
        "type": "websocket",
        "path": "/api/v1/dashboard/ws",
        "query_string": f"token={token}".encode("utf-8"),
        "headers": [],
    }
    fake_ws = HTTPConnection(scope)
    with pytest.raises(HTTPException) as exc_info:
        await get_current_user_ws(fake_ws)
    assert exc_info.value.status_code == 401


@pytest.mark.asyncio
async def test_connect_repo_verifies_github_ownership_and_webhook_resolves_by_id(
    client: AsyncClient, db_session: AsyncSession
):
    """
    Verifies POST /api/v1/repos/connect enforces GitHub repo access & ID consistency,
    and POST /api/v1/webhooks/github resolves by unique repository.id even if full_name changed.
    """
    import hashlib
    import hmac
    import json
    from backend.app.core.config import settings

    user = User(
        github_user_id=951001,
        github_username="owner_check_user",
        github_access_token_encrypted=encrypt_token("tok_owner_check"),
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)

    headers = {"Authorization": f"Bearer {create_session_token(str(user.id))}"}
    payload = {
        "github_repo_id": 95100101,
        "name": "target-repo",
        "owner": "other-org",
        "full_name": "other-org/target-repo",
    }

    # 1. Read-only permissions on GitHub -> 403 Forbidden
    mock_resp_readonly = AsyncMock()
    mock_resp_readonly.status_code = 200
    mock_resp_readonly.json = lambda: {
        "id": 95100101,
        "name": "target-repo",
        "owner": {"login": "other-org"},
        "full_name": "other-org/target-repo",
        "permissions": {"admin": False, "push": False, "pull": True},
    }
    with patch(
        "backend.app.services.github_client.GitHubClient._request_with_backoff",
        new_callable=AsyncMock,
        return_value=mock_resp_readonly,
    ):
        res_readonly = await client.post("/api/v1/repos/connect", json=payload, headers=headers)
        assert res_readonly.status_code == 403

    # 2. Mismatched github_repo_id -> 400 Bad Request
    with patch(
        "backend.app.services.github_client.GitHubClient.verify_repo_access",
        new_callable=AsyncMock,
        return_value={
            "id": 99999999,
            "name": "target-repo",
            "owner": {"login": "other-org"},
            "full_name": "other-org/target-repo",
            "permissions": {"admin": True, "push": True},
        },
    ):
        res_mismatch = await client.post("/api/v1/repos/connect", json=payload, headers=headers)
        assert res_mismatch.status_code == 400

    # 3. Valid ownership -> 201 Created, and webhook lookup by repository.id succeeds even if full_name renamed
    with patch(
        "backend.app.services.github_client.GitHubClient.verify_repo_access",
        new_callable=AsyncMock,
        return_value={
            "id": 95100101,
            "name": "target-repo",
            "owner": {"login": "owner_check_user"},
            "full_name": "owner_check_user/target-repo",
            "permissions": {"admin": True, "push": True},
        },
    ):
        res_ok = await client.post("/api/v1/repos/connect", json=payload, headers=headers)
        assert res_ok.status_code == 201
        assert res_ok.json()["full_name"] == "owner_check_user/target-repo"

    hook_payload = {
        "action": "opened",
        "issue": {"number": 1, "title": "Renamed repo issue"},
        "repository": {
            "id": 95100101,
            "full_name": "owner_check_user/renamed-repo",
        },
    }
    raw_bytes = json.dumps(hook_payload).encode("utf-8")
    sig = "sha256=" + hmac.new(
        settings.GITHUB_WEBHOOK_SECRET.strip().encode("utf-8"),
        raw_bytes,
        hashlib.sha256,
    ).hexdigest()
    hook_res = await client.post(
        "/api/v1/webhooks/github",
        content=raw_bytes,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Event": "issues",
            "X-GitHub-Delivery": str(uuid.uuid4()),
            "X-Hub-Signature-256": sig,
        },
    )
    assert hook_res.status_code == 202



