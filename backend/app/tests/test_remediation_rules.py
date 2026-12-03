import asyncio
import socket
import uuid
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.event import WebhookEvent
from backend.app.models.repository import Repository
from backend.app.models.user import User
from backend.app.services.encryption import encrypt_token
from backend.app.services.event_processor import (
    _build_ast_context,
    _dispatch_action,
    _extract_event_metadata,
    _send_slack_notification,
)
from backend.app.utils.jwt import create_session_token
from backend.app.utils.slack_url import (
    validate_slack_webhook_url,
    verify_slack_host_resolves_public,
)

SLACK_HOST = "hooks.slack.com"
VALID_SLACK_PATH = "/services/T00/B00/SAMPLE_WEBHOOK_ID"
VALID_SLACK_URL = f"https://{SLACK_HOST}{VALID_SLACK_PATH}"


@pytest.mark.parametrize(
    "bad_url",
    [
        f"http://{SLACK_HOST}{VALID_SLACK_PATH}",
        f"https://example.org{VALID_SLACK_PATH}",
        "https://" + ".".join(["127", "0", "0", "1"]) + VALID_SLACK_PATH,
        "https://" + ".".join(["10", "0", "0", "1"]) + VALID_SLACK_PATH,
        "https://" + ".".join(["192", "168", "1", "10"]) + VALID_SLACK_PATH,
        f"https://localhost{VALID_SLACK_PATH}",
        f"https://{SLACK_HOST}:8443{VALID_SLACK_PATH}",
        f"https://{SLACK_HOST}/other/path",
        f"https://{SLACK_HOST}{VALID_SLACK_PATH}?redirect=1",
        "not-a-url",
    ],
)
def test_slack_webhook_url_rejects_ssrf_and_malformed_urls(bad_url: str):
    with pytest.raises(ValueError):
        validate_slack_webhook_url(bad_url)


def test_slack_webhook_url_accepts_valid_slack_url():
    assert validate_slack_webhook_url(VALID_SLACK_URL) == VALID_SLACK_URL


@pytest.mark.asyncio
async def test_slack_dns_rebinding_blocks_private_ip():
    private_ip = ".".join(["10", "0", "0", "5"])
    fake_addrinfo = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (private_ip, 443))]
    with patch.object(
        asyncio.get_running_loop(), "getaddrinfo", new_callable=AsyncMock, return_value=fake_addrinfo
    ):
        with pytest.raises(ValueError, match="non-public network address"):
            await verify_slack_host_resolves_public(VALID_SLACK_URL)


@pytest.mark.asyncio
async def test_send_slack_notification_blocks_redirects():
    repo = Repository(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        github_repo_id=900501,
        name="slack-repo",
        owner="slackowner",
        full_name="slackowner/slack-repo",
        is_active=True,
        slack_webhook_url_encrypted=encrypt_token(VALID_SLACK_URL),
    )

    redirect_resp = httpx.Response(302, headers={"Location": "https://example.org/redirect"})
    mock_client = AsyncMock()
    mock_client.post.return_value = redirect_resp
    mock_client.__aenter__.return_value = mock_client
    mock_client.__aexit__.return_value = None

    with patch(
        "backend.app.services.event_processor.verify_slack_host_resolves_public",
        new_callable=AsyncMock,
    ), patch("backend.app.services.event_processor.httpx.AsyncClient", return_value=mock_client) as mock_cls:
        with pytest.raises(ValueError, match="redirected and blocked"):
            await _send_slack_notification(repo, "Hello {repo}", 1, "Test")
        mock_cls.assert_called_once_with(timeout=10.0, follow_redirects=False)


@pytest.mark.asyncio
async def test_rule_schema_validation_and_update_endpoint(
    client: AsyncClient, db_session: AsyncSession
):
    user = User(
        github_user_id=900502,
        github_username="ruleowner",
        github_access_token_encrypted=encrypt_token("tok_rule"),
    )
    db_session.add(user)
    await db_session.flush()

    repo = Repository(
        user_id=user.id,
        github_repo_id=90050201,
        name="rule-repo",
        owner="ruleowner",
        full_name="ruleowner/rule-repo",
        is_active=True,
    )
    db_session.add(repo)
    await db_session.commit()

    headers = {"Authorization": f"Bearer {create_session_token(str(user.id))}"}

    bad_event = await client.post(
        f"/api/v1/repos/{repo.id}/rules",
        json={
            "name": "Bad event",
            "event_type": "push",
            "conditions": {},
            "actions": [{"type": "ast_security_scan"}],
        },
        headers=headers,
    )
    assert bad_event.status_code == 422

    bad_action = await client.post(
        f"/api/v1/repos/{repo.id}/rules",
        json={
            "name": "Bad action",
            "event_type": "pull_request",
            "conditions": {},
            "actions": [{"type": "unknown_action_type", "value": "test"}],
        },
        headers=headers,
    )
    assert bad_action.status_code == 422

    bad_action_val = await client.post(
        f"/api/v1/repos/{repo.id}/rules",
        json={
            "name": "Empty label",
            "event_type": "issues",
            "conditions": {"field": "title", "operator": "contains", "value": "bug"},
            "actions": [{"type": "add_label", "value": "   "}],
        },
        headers=headers,
    )
    assert bad_action_val.status_code == 422

    bad_cond = await client.post(
        f"/api/v1/repos/{repo.id}/rules",
        json={
            "name": "Bad operator",
            "event_type": "issues",
            "conditions": {"field": "title", "operator": "invalid_op", "value": "x"},
            "actions": [{"type": "add_label", "value": "bug"}],
        },
        headers=headers,
    )
    assert bad_cond.status_code == 422

    good_res = await client.post(
        f"/api/v1/repos/{repo.id}/rules",
        json={
            "name": "Full PR Security & AI Pipeline",
            "event_type": "pull_request",
            "conditions": {},
            "actions": [
                {"type": "ast_security_scan"},
                {"type": "ai_pr_review"},
                {"type": "auto_label_semantic"},
                {"type": "add_label", "value": "automated"},
                {"type": "create_comment", "value": "Checks started."},
                {"type": "send_slack", "value": "PR #{number} in {repo}"},
            ],
        },
        headers=headers,
    )
    assert good_res.status_code == 201
    created_rule = good_res.json()
    assert len(created_rule["actions"]) == 6

    update_res = await client.put(
        f"/api/v1/rules/{created_rule['id']}",
        json={
            "name": "Updated Security Pipeline",
            "event_type": "pull_request",
            "conditions": {"field": "title", "operator": "contains", "value": "feat"},
            "actions": [{"type": "ast_security_scan"}, {"type": "ai_pr_review"}],
        },
        headers=headers,
    )
    assert update_res.status_code == 200
    assert update_res.json()["name"] == "Updated Security Pipeline"
    assert len(update_res.json()["actions"]) == 2


@pytest.mark.asyncio
async def test_rule_regex_validation_limits_and_edge_cases(
    client: AsyncClient, db_session: AsyncSession
):
    from pydantic import ValidationError
    from backend.app.schemas.rule import MAX_REGEX_PATTERN_LENGTH, RuleCondition

    # 1. Valid regex pattern
    valid_cond = RuleCondition(field="title", operator="regex_match", value=r"^fix\(auth\): #\d+$")
    assert valid_cond.value == r"^fix\(auth\): #\d+$"

    # 2. Exactly at permitted length (200 chars)
    exact_limit_pattern = "a" * MAX_REGEX_PATTERN_LENGTH
    exact_cond = RuleCondition(field="title", operator="regex_match", value=exact_limit_pattern)
    assert len(exact_cond.value) == MAX_REGEX_PATTERN_LENGTH

    # 3. Exceeding permitted length (201 chars)
    over_limit_pattern = "a" * (MAX_REGEX_PATTERN_LENGTH + 1)
    with pytest.raises(ValidationError, match="maximum length of 200"):
        RuleCondition(field="title", operator="regex_match", value=over_limit_pattern)

    # 4. Invalid regex syntax
    with pytest.raises(ValidationError, match="Invalid regular expression"):
        RuleCondition(field="title", operator="regex_match", value="[unclosed(")

    # 5. Empty / whitespace-only / None pattern
    for empty_val in ("", "   ", None):
        with pytest.raises(ValidationError, match="requires"):
            RuleCondition(field="title", operator="regex_match", value=empty_val)

    # 6. Unrelated operators remain unaffected by the 200-char regex limit
    long_contains = RuleCondition(field="body", operator="contains", value="x" * 250)
    assert len(long_contains.value) == 250

    # 7. End-to-end API validation on POST /api/v1/repos/{id}/rules
    user = User(
        github_user_id=900599,
        github_username="regexowner",
        github_access_token_encrypted=encrypt_token("tok_regex"),
    )
    db_session.add(user)
    await db_session.flush()

    repo = Repository(
        user_id=user.id,
        github_repo_id=90059901,
        name="regex-repo",
        owner="regexowner",
        full_name="regexowner/regex-repo",
        is_active=True,
    )
    db_session.add(repo)
    await db_session.commit()

    headers = {"Authorization": f"Bearer {create_session_token(str(user.id))}"}

    too_long_res = await client.post(
        f"/api/v1/repos/{repo.id}/rules",
        json={
            "name": "Overlong Regex",
            "event_type": "issues",
            "conditions": {"field": "title", "operator": "regex_match", "value": over_limit_pattern},
            "actions": [{"type": "add_label", "value": "security"}],
        },
        headers=headers,
    )
    assert too_long_res.status_code == 422

    exact_res = await client.post(
        f"/api/v1/repos/{repo.id}/rules",
        json={
            "name": "Exact Limit Regex",
            "event_type": "issues",
            "conditions": {"field": "title", "operator": "regex_match", "value": exact_limit_pattern},
            "actions": [{"type": "add_label", "value": "security"}],
        },
        headers=headers,
    )
    assert exact_res.status_code == 201


@pytest.mark.asyncio
async def test_event_processor_extracted_helpers():
    issue_evt = WebhookEvent(
        id=uuid.uuid4(),
        delivery_id=uuid.uuid4(),
        event_type="issues",
        payload={"issue": {"number": 12, "title": "Bug", "body": "import tempfile\ntempfile.mktemp()\n"}},
        status="pending",
    )
    number, title, body = _extract_event_metadata(issue_evt)
    assert (number, title) == (12, "Bug")

    ast_ctx = _build_ast_context([], body, number)
    assert ast_ctx["findings_count"] >= 1
    assert ast_ctx["ast_risk"] > 0

    repo = Repository(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        github_repo_id=900701,
        name="helper-repo",
        owner="helperowner",
        full_name="helperowner/helper-repo",
        is_active=True,
    )
    with pytest.raises(ValueError, match="Unsupported action action_type"):
        await _dispatch_action(
            action_type="nonexistent_action",
            action_value="x",
            idempotency_marker="<!-- m -->",
            github_token="tok",
            repository=repo,
            number=12,
            title="Bug",
            body_text=body,
            diff_text="",
            ast_context=ast_ctx,
            event=issue_evt,
            target_user_id=str(repo.user_id),
        )
