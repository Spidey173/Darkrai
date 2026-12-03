import asyncio
import hashlib
import json
import logging
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Optional, Tuple
from uuid import UUID
import httpx
from sqlalchemy import select, update, or_

from backend.app.core.config import settings
from backend.app.db.session import async_session_maker
from backend.app.models.event import WebhookEvent
from backend.app.models.repository import Repository
from backend.app.models.rule import Rule
from backend.app.models.action_log import ActionLog
from backend.app.models.user import User
from backend.app.services.encryption import decrypt_token
from backend.app.services.github_client import GitHubClient
from backend.app.services.rule_engine import RuleEngine
from backend.app.services.ast_reviewer import ASTSecurityLinter, ASTAnalysisReport, parse_changed_line_numbers, score_findings
from backend.app.services.ai_reviewer import AIReviewer
from backend.app.services.event_stream import stream_broker
from backend.app.utils.slack_url import (
    validate_slack_webhook_url,
    verify_slack_host_resolves_public,
)

logger = logging.getLogger("app.services.event_processor")

MAX_PR_FILES_TO_ANALYZE = 25
MAX_AST_FILE_BYTES = 500_000


async def process_webhook_event(
    event_id: str,
    db: Optional[Any] = None,
    event: Optional[WebhookEvent] = None,
    repository: Optional[Repository] = None,
    owner_user: Optional[User] = None,
    worker_id: Optional[str] = None,
    lease_duration_seconds: int = 30
) -> None:
    if db is None:
        async with async_session_maker() as session:
            await _process_core(
                session, event_id, event, repository, owner_user,
                worker_id=worker_id, lease_duration_seconds=lease_duration_seconds
            )
    else:
        await _process_core(
            db, event_id, event, repository, owner_user,
            worker_id=worker_id, lease_duration_seconds=lease_duration_seconds
        )


async def _claim_event_lease(
    db: Any,
    parsed_id: UUID,
    active_worker_id: str,
    lease_duration_seconds: int,
) -> Optional[WebhookEvent]:
    """Atomically claims a webhook event lease if pending, retrying, or lease-expired."""
    now = datetime.now(timezone.utc)
    lease_expiry = now + timedelta(seconds=lease_duration_seconds)

    claim_stmt = (
        update(WebhookEvent)
        .where(
            WebhookEvent.id == parsed_id,
            or_(
                WebhookEvent.status.in_(["pending", "retrying"]),
                (WebhookEvent.status == "processing") & (WebhookEvent.lease_expires_at <= now)
            )
        )
        .values(
            status="processing",
            worker_id=active_worker_id,
            lease_expires_at=lease_expiry,
            updated_at=now
        )
    )
    claim_res = await db.execute(claim_stmt)
    await db.commit()

    if claim_res.rowcount == 0:
        chk_res = await db.execute(select(WebhookEvent).where(WebhookEvent.id == parsed_id))
        existing_evt = chk_res.scalar_one_or_none()
        st = existing_evt.status if existing_evt else "missing"
        w_id = existing_evt.worker_id if existing_evt else "none"
        exp = existing_evt.lease_expires_at.isoformat() if existing_evt and existing_evt.lease_expires_at else "none"
        logger.info(
            "Webhook event '%s' not claimable (status='%s', worker='%s', lease_expires='%s'). Skipping duplicate/concurrent execution.",
            parsed_id, st, w_id, exp
        )
        return None

    result = await db.execute(select(WebhookEvent).where(WebhookEvent.id == parsed_id))
    claimed_event = result.scalar_one_or_none()
    if not claimed_event:
        logger.error("Webhook event '%s' not found after claiming.", parsed_id)
    return claimed_event


def _start_lease_renewal(
    parsed_id: UUID,
    active_worker_id: str,
    lease_duration_seconds: int,
) -> Tuple[asyncio.Event, asyncio.Task]:
    """Starts a background heartbeat task that extends the worker lease while processing."""
    stop_event = asyncio.Event()

    async def _lease_renewal_loop() -> None:
        interval = max(5.0, min(15.0, lease_duration_seconds / 2.0))
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval)
                break
            except asyncio.TimeoutError:
                pass

            try:
                async with async_session_maker() as renewal_session:
                    new_expiry = datetime.now(timezone.utc) + timedelta(seconds=lease_duration_seconds)
                    renew_stmt = (
                        update(WebhookEvent)
                        .where(
                            WebhookEvent.id == parsed_id,
                            WebhookEvent.worker_id == active_worker_id,
                            WebhookEvent.status == "processing"
                        )
                        .values(
                            lease_expires_at=new_expiry,
                            updated_at=datetime.now(timezone.utc)
                        )
                    )
                    await renewal_session.execute(renew_stmt)
                    await renewal_session.commit()
            except Exception as ren_err:
                logger.debug("Lease renewal tick error on event %s: %s", parsed_id, ren_err)

    return stop_event, asyncio.create_task(_lease_renewal_loop())


async def _resolve_event_context(
    db: Any,
    event: WebhookEvent,
    repository: Optional[Repository],
    owner_user: Optional[User],
) -> Tuple[Repository, User]:
    """Resolves the target repository and owner user for a webhook event."""
    if repository is None:
        repo_result = await db.execute(
            select(Repository).where(Repository.id == event.repository_id)
        )
        repository = repo_result.scalar_one_or_none()
    if not repository:
        raise ValueError("Associated repository details not found.")

    if owner_user is None:
        if "user" in repository.__dict__ and repository.__dict__["user"] is not None:
            owner_user = repository.user
        else:
            user_result = await db.execute(select(User).where(User.id == repository.user_id))
            owner_user = user_result.scalar_one_or_none()
    if not owner_user:
        raise ValueError("Repository owner credential record missing.")

    return repository, owner_user


def _extract_event_metadata(event: WebhookEvent) -> Tuple[Optional[int], str, str]:
    """Extracts issue/PR number, title, and body from a webhook payload."""
    payload = event.payload or {}
    if event.event_type == "issues":
        issue_data = payload.get("issue", {})
        return issue_data.get("number"), issue_data.get("title", ""), issue_data.get("body", "")
    if event.event_type == "pull_request":
        pr_data = payload.get("pull_request", {})
        return pr_data.get("number"), pr_data.get("title", ""), pr_data.get("body", "")
    return None, "", ""


async def _fetch_pr_ast_reports_and_diff(
    github_token: str,
    repository: Repository,
    pr_data: Dict[str, Any],
    number: int,
) -> Tuple[List[ASTAnalysisReport], str]:
    """Fetches changed Python files from the PR head repository, runs AST scans, and fetches the PR diff."""
    head_info = pr_data.get("head", {})
    head_sha = head_info.get("sha", "HEAD")
    head_repo = head_info.get("repo")
    head_owner = (
        head_repo.get("owner", {}).get("login")
        if (head_repo and isinstance(head_repo.get("owner"), dict) and head_repo.get("owner", {}).get("login"))
        else repository.owner
    )
    head_name = (
        head_repo.get("name")
        if (head_repo and head_repo.get("name"))
        else repository.name
    )

    try:
        pr_files = await GitHubClient.fetch_pull_request_files(
            github_token, repository.owner, repository.name, number
        )
    except Exception as fe_err:
        logger.warning("Could not fetch PR files for AST review: %s", fe_err)
        pr_files = []

    py_files = [
        f for f in pr_files
        if f.get("filename", "").endswith(".py") and f.get("status") not in ("removed",)
    ]

    if len(py_files) > MAX_PR_FILES_TO_ANALYZE:
        logger.warning(
            "PR #%s contains %d changed Python files; analyzing first %d files to preserve API quota.",
            number, len(py_files), MAX_PR_FILES_TO_ANALYZE
        )
        py_files = py_files[:MAX_PR_FILES_TO_ANALYZE]

    all_file_reports: List[ASTAnalysisReport] = []
    for py_f in py_files:
        filename = py_f.get("filename", "")
        file_status = py_f.get("status", "")
        patch = py_f.get("patch", "")

        if file_status == "renamed" and (not patch or py_f.get("changes") == 0):
            continue

        changed_lines = parse_changed_line_numbers(patch)
        try:
            full_code = await GitHubClient.fetch_file_content(
                github_token, head_owner, head_name, filename, ref=head_sha
            )
        except Exception as file_err:
            logger.warning(
                "Could not fetch full file content for %s from %s/%s at %s: %s",
                filename, head_owner, head_name, head_sha, file_err
            )
            full_code = None

        if full_code and len(full_code.encode("utf-8")) > MAX_AST_FILE_BYTES:
            logger.warning(
                "File %s (%d bytes) exceeds AST analysis size cap. Skipping.",
                filename, len(full_code)
            )
            full_code = None

        if full_code:
            raw_report = ASTSecurityLinter.analyze_code(full_code, filename=filename)
            pr_report = raw_report.filter_to_changed_lines(changed_lines) if changed_lines else raw_report
            all_file_reports.append(pr_report)

    diff_text = ""
    try:
        diff_text = await GitHubClient.fetch_pull_request_diff(
            github_token, repository.owner, repository.name, number
        )
    except Exception as diff_err:
        logger.warning("Could not fetch PR diff: %s", diff_err)

    return all_file_reports, diff_text


def _build_ast_context(
    all_file_reports: List[ASTAnalysisReport],
    body_text: str,
    number: Optional[int],
) -> Dict[str, Any]:
    """Aggregates per-file AST reports (or inline body code) into rule evaluation context."""
    if all_file_reports:
        all_findings = [f for r in all_file_reports for f in r.findings]
        combined_risk, combined_safe = score_findings(all_findings)
        combined_report = ASTAnalysisReport(
            filename=f"PR #{number}",
            is_safe=combined_safe,
            risk_score=combined_risk,
            total_findings=len(all_findings),
            findings=all_findings,
            analyzed_lines=sum(r.analyzed_lines for r in all_file_reports)
        )
        return {
            "is_safe": combined_report.is_safe,
            "ast_risk": combined_report.risk_score,
            "findings_count": combined_report.total_findings,
            "ast_report": combined_report
        }

    if body_text and ("def " in body_text or "import " in body_text or "class " in body_text):
        ast_report = ASTSecurityLinter.analyze_code(body_text, filename=f"PR_{number or 0}.py")
        return {
            "is_safe": ast_report.is_safe,
            "ast_risk": ast_report.risk_score,
            "findings_count": ast_report.total_findings,
            "ast_report": ast_report
        }

    return {}


async def _load_active_rules(db: Any, repository: Repository, event_type: str) -> List[Rule]:
    """Loads active automation rules matching the repository and event type."""
    if "rules" in repository.__dict__ and repository.__dict__["rules"]:
        return [r for r in repository.rules if r.event_type == event_type and r.is_active]

    rules_result = await db.execute(
        select(Rule).where(
            Rule.repository_id == repository.id,
            Rule.event_type == event_type,
            Rule.is_active == True
        )
    )
    return list(rules_result.scalars().all())


async def _reconcile_in_progress_action(
    action_type: str,
    action_value: Any,
    idempotency_key: str,
    idempotency_marker: str,
    github_token: str,
    repository: Repository,
    number: Optional[int],
) -> bool:
    """Checks external GitHub state to reconcile an interrupted in_progress action."""
    if not number:
        return False

    if action_type in ("create_comment", "ast_security_scan", "ai_pr_review"):
        try:
            existing_comments = await GitHubClient.list_issue_comments(
                github_token, repository.owner, repository.name, number
            )
            for c in existing_comments:
                if idempotency_marker in (c.get("body") or ""):
                    logger.info(
                        "Reconciled in_progress action '%s' (key=%s): comment with marker already exists on GitHub. Skipping duplicate call.",
                        action_type, idempotency_key[:12]
                    )
                    return True
        except Exception as rec_err:
            logger.warning("External comment reconciliation check failed: %s", rec_err)
    elif action_type in ("add_label", "auto_label_semantic"):
        try:
            existing_labels = await GitHubClient.list_issue_labels(
                github_token, repository.owner, repository.name, number
            )
            if action_type == "add_label" and action_value in existing_labels:
                logger.info(
                    "Reconciled in_progress action '%s' (key=%s): label '%s' already exists on GitHub. Skipping duplicate call.",
                    action_type, idempotency_key[:12], action_value
                )
                return True
        except Exception as rec_err:
            logger.warning("External label reconciliation check failed: %s", rec_err)

    return False


def render_slack_template(
    template: str,
    *,
    number: Optional[int] = None,
    title: Optional[str] = None,
    repo: Optional[str] = None,
) -> str:
    """
    Safely substitutes only the supported Slack placeholders ({number}, {title}, {repo})
    using explicit string replacement. Unknown placeholders and braces remain literal text
    and never raise KeyError/ValueError or evaluate expressions.
    """
    rendered = str(template or "")
    replacements = {
        "{number}": "" if number is None else str(number),
        "{title}": "" if title is None else str(title),
        "{repo}": "" if repo is None else str(repo),
    }
    for placeholder, replacement in replacements.items():
        rendered = rendered.replace(placeholder, replacement)
    return rendered


async def _send_slack_notification(
    repository: Repository,
    action_value: str,
    number: Optional[int],
    title: str,
) -> Dict[str, Any]:
    """Validates Slack webhook URL against SSRF, disables redirects, and posts notification."""
    raw_slack_url = decrypt_token(repository.slack_webhook_url_encrypted)
    if not raw_slack_url:
        raise ValueError("Slack Webhook URL is not configured on this repository.")

    validated_url = validate_slack_webhook_url(raw_slack_url)
    await verify_slack_host_resolves_public(validated_url)

    formatted_message = render_slack_template(
        action_value,
        number=number,
        title=title,
        repo=repository.full_name,
    )

    async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
        slack_res = await client.post(validated_url, json={"text": formatted_message})
        if 300 <= slack_res.status_code < 400:
            raise ValueError("Slack webhook request was redirected and blocked.")
        if slack_res.status_code not in (200, 201, 204):
            raise ValueError(f"Slack API returned status {slack_res.status_code}.")
        return {"message": formatted_message, "status_code": slack_res.status_code}


async def _execute_ast_security_scan(
    ast_context: Dict[str, Any],
    body_text: str,
    number: Optional[int],
    github_token: str,
    repository: Repository,
    idempotency_marker: str,
    event: WebhookEvent,
    target_user_id: str,
) -> Dict[str, Any]:
    """Runs or reuses AST security analysis and posts warnings/labels when unsafe."""
    scan_report = ast_context.get("ast_report")
    if not scan_report:
        code_to_scan = body_text or ""
        scan_report = ASTSecurityLinter.analyze_code(code_to_scan, filename=f"PR_{number or 'patch'}.py")
    details = scan_report.to_dict()

    if not scan_report.is_safe and number:
        warning_md = f"{scan_report.generate_markdown_summary()}\n\n{idempotency_marker}"
        await GitHubClient.add_comment_to_issue(
            github_token, repository.owner, repository.name, number, warning_md
        )
        await GitHubClient.add_label_to_issue(
            github_token, repository.owner, repository.name, number, "security:alert"
        )

    await stream_broker.broadcast("ast_scan:completed", {
        "event_id": str(event.id),
        "is_safe": scan_report.is_safe,
        "risk_score": scan_report.risk_score,
        "findings": scan_report.total_findings
    }, level="INFO" if scan_report.is_safe else "WARNING", user_id=target_user_id)
    return details


async def _execute_ai_pr_review(
    title: str,
    body_text: str,
    diff_text: str,
    number: Optional[int],
    github_token: str,
    repository: Repository,
    idempotency_marker: str,
    event: WebhookEvent,
    target_user_id: str,
) -> Dict[str, Any]:
    """Executes AI/AST PR review and posts the review comment and suggested labels."""
    code_to_review = diff_text or body_text or ""
    review_result = await AIReviewer.review_pull_request(
        pr_title=title,
        pr_body=body_text,
        diff_or_code=code_to_review,
        filename=f"PR_{number or 'review'}.py"
    )
    details: Dict[str, Any] = {
        "provider": review_result["provider"],
        "risk_score": review_result["risk_score"],
        "suggested_labels": review_result["suggested_labels"]
    }
    if review_result.get("fallback_reason"):
        details["fallback_reason"] = review_result["fallback_reason"]

    if number:
        review_comment_with_marker = f"{review_result['review_comment']}\n\n{idempotency_marker}"
        await GitHubClient.add_comment_to_issue(
            github_token, repository.owner, repository.name, number,
            review_comment_with_marker
        )
        failed_labels: List[Dict[str, str]] = []
        for lbl in review_result["suggested_labels"]:
            try:
                await GitHubClient.add_label_to_issue(
                    github_token, repository.owner, repository.name, number, lbl
                )
            except Exception as lbl_err:
                logger.warning(
                    "Failed to apply AI review label '%s' on %s#%s (%s).",
                    lbl, repository.full_name, number, type(lbl_err).__name__
                )
                failed_labels.append({"label": lbl, "error": type(lbl_err).__name__})
        if failed_labels:
            details["failed_labels"] = failed_labels

    await stream_broker.broadcast("ai_review:posted", {
        "event_id": str(event.id),
        "provider": review_result["provider"],
        "labels": review_result["suggested_labels"]
    }, user_id=target_user_id)
    return details


async def _execute_auto_label_semantic(
    title: str,
    body_text: str,
    diff_text: str,
    number: Optional[int],
    github_token: str,
    repository: Repository,
    event: WebhookEvent,
    target_user_id: str,
) -> Dict[str, Any]:
    """Computes and applies semantic labels based on PR/issue content and AST findings."""
    code_sample = diff_text or body_text or ""
    report = ASTSecurityLinter.analyze_code(code_sample)
    structure = AIReviewer._extract_code_structure(code_sample)
    labels = AIReviewer._generate_semantic_labels(title, body_text, report, structure)

    applied_labels: List[str] = []
    failed_labels: List[Dict[str, str]] = []
    if number:
        for lbl in labels:
            try:
                await GitHubClient.add_label_to_issue(
                    github_token, repository.owner, repository.name, number, lbl
                )
                applied_labels.append(lbl)
            except Exception as lbl_err:
                logger.warning(
                    "Failed to apply semantic label '%s' on %s#%s (%s).",
                    lbl, repository.full_name, number, type(lbl_err).__name__
                )
                failed_labels.append({"label": lbl, "error": type(lbl_err).__name__})

    result_details: Dict[str, Any] = {"labels": labels}
    if applied_labels:
        result_details["applied_labels"] = applied_labels
    if failed_labels:
        result_details["failed_labels"] = failed_labels

    if number and labels and not applied_labels:
        result_details["_action_failed"] = True
        result_details["error"] = (
            f"Failed to apply semantic labels on {repository.full_name}#{number}."
        )
        return result_details

    await stream_broker.broadcast("labels:applied", {
        "event_id": str(event.id),
        "labels": applied_labels if number else labels
    }, user_id=target_user_id)
    return result_details


async def _dispatch_action(
    action_type: str,
    action_value: Any,
    idempotency_marker: str,
    github_token: str,
    repository: Repository,
    number: Optional[int],
    title: str,
    body_text: str,
    diff_text: str,
    ast_context: Dict[str, Any],
    event: WebhookEvent,
    target_user_id: str,
) -> Dict[str, Any]:
    """Dispatches a single validated rule action and returns its audit details."""
    if action_type == "add_label" and number:
        res = await GitHubClient.add_label_to_issue(
            github_token, repository.owner, repository.name, number, action_value
        )
        return {"label": action_value, "response": res}

    if action_type == "create_comment" and number:
        comment_with_marker = f"{action_value}\n\n{idempotency_marker}"
        res = await GitHubClient.add_comment_to_issue(
            github_token, repository.owner, repository.name, number, comment_with_marker
        )
        return {"comment": action_value, "response": res}

    if action_type == "send_slack":
        return await _send_slack_notification(repository, action_value, number, title)

    if action_type == "ast_security_scan":
        return await _execute_ast_security_scan(
            ast_context, body_text, number, github_token, repository,
            idempotency_marker, event, target_user_id
        )

    if action_type == "ai_pr_review":
        return await _execute_ai_pr_review(
            title, body_text, diff_text, number, github_token, repository,
            idempotency_marker, event, target_user_id
        )

    if action_type == "auto_label_semantic":
        return await _execute_auto_label_semantic(
            title, body_text, diff_text, number, github_token, repository,
            event, target_user_id
        )

    raise ValueError(f"Unsupported action action_type: {action_type}")


async def _process_core(
    db: Any,
    event_id: str,
    event: Optional[WebhookEvent],
    repository: Optional[Repository],
    owner_user: Optional[User],
    worker_id: Optional[str] = None,
    lease_duration_seconds: int = 30
) -> None:
    try:
        parsed_id = event_id if isinstance(event_id, UUID) else UUID(str(event_id))
    except Exception:
        logger.error("Invalid event_id format: %s", event_id)
        return

    active_worker_id = worker_id or f"worker-{UUID(int=parsed_id.int).hex[:8]}"
    event = await _claim_event_lease(db, parsed_id, active_worker_id, lease_duration_seconds)
    if not event:
        return

    lease_renewal_stop, renewal_task = _start_lease_renewal(
        parsed_id, active_worker_id, lease_duration_seconds
    )
    target_user_id: Optional[str] = None

    try:
        repository, owner_user = await _resolve_event_context(db, event, repository, owner_user)
        target_user_id = str(owner_user.id)

        await stream_broker.broadcast("event:processing_started", {
            "event_id": str(event.id),
            "event_type": event.event_type,
            "action": event.action,
            "delivery_id": str(event.delivery_id),
            "worker_id": active_worker_id
        }, user_id=target_user_id)

        if not repository.is_active:
            logger.warning("Repository '%s' is inactive. Skipping action execution.", repository.full_name)
            event.status = "completed"
            event.processed_at = datetime.now(timezone.utc)
            event.lease_expires_at = None
            await db.commit()
            return

        github_token = decrypt_token(owner_user.github_access_token_encrypted)

        if event.action not in ("opened", "synchronize", None):
            logger.info("Skipping event '%s' with non-trigger action '%s'.", event.id, event.action)
            event.status = "completed"
            event.processed_at = datetime.now(timezone.utc)
            event.lease_expires_at = None
            await db.commit()
            return

        payload = event.payload or {}
        number, title, body_text = _extract_event_metadata(event)
        diff_text = ""
        all_file_reports: List[ASTAnalysisReport] = []

        if event.event_type == "pull_request" and number:
            pr_data = payload.get("pull_request", {})
            all_file_reports, diff_text = await _fetch_pr_ast_reports_and_diff(
                github_token, repository, pr_data, number
            )

        ast_context = _build_ast_context(all_file_reports, body_text, number)
        active_rules = await _load_active_rules(db, repository, event.event_type)

        for rule in active_rules:
            if not RuleEngine.evaluate_rule(payload, event.event_type, rule.conditions, context=ast_context):
                continue

            logger.info("Rule '%s' matched event '%s'. Executing actions.", rule.name, event.id)
            await stream_broker.broadcast("rule:matched", {
                "rule_id": str(rule.id),
                "rule_name": rule.name,
                "event_id": str(event.id)
            }, user_id=target_user_id)

            for action in rule.actions:
                action_type = action.get("type")
                action_value = action.get("value")

                action_val_repr = (
                    json.dumps(action_value, sort_keys=True)
                    if isinstance(action_value, (dict, list))
                    else str(action_value)
                )
                action_fingerprint = f"{event.id}:{rule.id}:{action_type}:{action_val_repr}"
                idempotency_key = hashlib.sha256(action_fingerprint.encode("utf-8")).hexdigest()
                idempotency_marker = f"<!-- darkrai-idempotency:{idempotency_key} -->"

                duplicate_check = await db.execute(
                    select(ActionLog).where(ActionLog.idempotency_key == idempotency_key)
                )
                existing_action = duplicate_check.scalar_one_or_none()

                if existing_action and existing_action.status in ("success", "reconciled"):
                    logger.info(
                        "Action '%s' (key=%s) already successfully executed for event '%s'. Reconciling and skipping side effects.",
                        action_type, idempotency_key[:12], event.id
                    )
                    continue

                if existing_action and existing_action.status == "in_progress":
                    reconciled = await _reconcile_in_progress_action(
                        action_type, action_value, idempotency_key, idempotency_marker,
                        github_token, repository, number
                    )
                    if reconciled:
                        existing_action.status = "success"
                        existing_action.details = {**existing_action.details, "reconciled_after_crash": True}
                        await db.commit()
                        continue

                if not existing_action:
                    action_log = ActionLog(
                        webhook_event_id=event.id,
                        rule_id=rule.id,
                        action_type=action_type,
                        idempotency_key=idempotency_key,
                        status="in_progress",
                        details={"attempt": 1}
                    )
                    db.add(action_log)
                    await db.commit()
                    await db.refresh(action_log)
                else:
                    action_log = existing_action

                status_str = "success"
                details: Dict[str, Any] = {}
                try:
                    details = await _dispatch_action(
                        action_type=action_type,
                        action_value=action_value,
                        idempotency_marker=idempotency_marker,
                        github_token=github_token,
                        repository=repository,
                        number=number,
                        title=title,
                        body_text=body_text,
                        diff_text=diff_text,
                        ast_context=ast_context,
                        event=event,
                        target_user_id=target_user_id,
                    )
                    if isinstance(details, dict) and details.pop("_action_failed", False):
                        status_str = "failed"
                        logger.error(
                            "Action '%s' reported failure: %s",
                            action_type,
                            details.get("error", "unknown failure"),
                        )
                except Exception as action_err:
                    logger.error("Failed action '%s': %s", action_type, str(action_err), exc_info=True)
                    status_str = "failed"
                    details = {"error": str(action_err)}

                action_log.status = status_str
                action_log.details = details
                await db.commit()

                await stream_broker.broadcast("action:dispatched", {
                    "event_id": str(event.id),
                    "action_type": action_type,
                    "status": status_str,
                    "rule_name": rule.name
                }, level="INFO" if status_str == "success" else "ERROR", user_id=target_user_id)

        event.status = "completed"
        event.processed_at = datetime.now(timezone.utc)
        event.lease_expires_at = None
        event.error_message = None

    except Exception as err:
        logger.error("Event processing crash on event '%s': %s", event_id, str(err), exc_info=True)
        event.retry_count = (event.retry_count or 0) + 1
        event.lease_expires_at = None
        event.updated_at = datetime.now(timezone.utc)
        if event.retry_count < settings.MAX_EVENT_RETRIES:
            event.status = "retrying"
        else:
            event.status = "failed"
        event.error_message = str(err)
        await stream_broker.broadcast("event:failed", {
            "event_id": str(event_id),
            "status": event.status,
            "retry_count": event.retry_count,
            "error": str(err)
        }, level="ERROR", user_id=target_user_id)
        raise

    finally:
        lease_renewal_stop.set()
        try:
            renewal_task.cancel()
            await renewal_task
        except (asyncio.CancelledError, Exception):
            pass

        await db.commit()
        await stream_broker.broadcast("event:completed", {
            "event_id": str(event_id),
            "status": event.status
        }, user_id=target_user_id)
