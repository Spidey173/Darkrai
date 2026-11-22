import json
import logging
import uuid as _uuid_module
from fastapi import APIRouter, Request, Header, HTTPException, status, Depends, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.deps import get_db
from backend.app.models.repository import Repository
from backend.app.models.event import WebhookEvent
from backend.app.utils.signature import verify_signature
from backend.app.services.encryption import decrypt_token
from backend.app.services.queue import event_queue
from backend.app.services.event_stream import stream_broker
from backend.app.core.config import settings

logger = logging.getLogger("app.api.v1.webhooks")
router = APIRouter()

# HTTP 413 Payload Too Large status code compatible across all Starlette / FastAPI versions
try:
    HTTP_413_PAYLOAD_TOO_LARGE = status.HTTP_413_CONTENT_TOO_LARGE
except AttributeError:
    try:
        HTTP_413_PAYLOAD_TOO_LARGE = status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
    except AttributeError:
        HTTP_413_PAYLOAD_TOO_LARGE = 413

@router.post("/github", status_code=status.HTTP_202_ACCEPTED)
@router.post("/github/{repo_identifier:path}", status_code=status.HTTP_202_ACCEPTED)
async def github_webhook_receiver(
    request: Request,
    response: Response,
    repo_identifier: str = None,
    x_github_event: str = Header(...),
    x_github_delivery: str = Header(...),
    x_hub_signature_256: str = Header(...),
    x_webhook_secret: str = Header(None, alias="X-Webhook-Secret"),
    x_repository_id: str = Header(None, alias="X-Repository-Id"),
    x_github_hook_target_id: str = Header(None, alias="X-GitHub-Hook-Installation-Target-ID"),
    db: AsyncSession = Depends(get_db)
) -> dict:
    # 1. Enforce payload size limits while streaming body chunks to prevent memory buffering / OOM attacks
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > settings.MAX_WEBHOOK_PAYLOAD_BYTES:
                raise HTTPException(
                    status_code=HTTP_413_PAYLOAD_TOO_LARGE,
                    detail=f"Webhook payload exceeds maximum size limit of {settings.MAX_WEBHOOK_PAYLOAD_BYTES} bytes."
                )
        except ValueError:
            pass

    body_chunks = []
    total_bytes = 0
    async for chunk in request.stream():
        total_bytes += len(chunk)
        if total_bytes > settings.MAX_WEBHOOK_PAYLOAD_BYTES:
            raise HTTPException(
                status_code=HTTP_413_PAYLOAD_TOO_LARGE,
                detail=f"Webhook payload exceeds maximum size limit of {settings.MAX_WEBHOOK_PAYLOAD_BYTES} bytes."
            )
        body_chunks.append(chunk)
    body = b"".join(body_chunks)

    # 2. Validate header presence and non-empty values
    if not x_github_event.strip() or not x_github_delivery.strip() or not x_hub_signature_256.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing required GitHub webhook headers."
        )

    # 3. Resolve webhook signing secret WITHOUT parsing JSON body
    target_secret = None
    resolved_repo = None

    if x_webhook_secret and x_webhook_secret.strip():
        target_secret = x_webhook_secret.strip()
    elif settings.GITHUB_WEBHOOK_SECRET and settings.GITHUB_WEBHOOK_SECRET.strip():
        target_secret = settings.GITHUB_WEBHOOK_SECRET.strip()
    else:
        # Check header, path parameter, or query parameter for repository identification
        repo_ref = (
            repo_identifier
            or x_repository_id
            or x_github_hook_target_id
            or request.query_params.get("repo_id")
            or request.query_params.get("repo")
        )
        if repo_ref:
            repo_stmt = select(Repository).options(
                joinedload(Repository.user), selectinload(Repository.rules)
            )
            try:
                repo_uuid = _uuid_module.UUID(str(repo_ref))
                repo_stmt = repo_stmt.where(Repository.id == repo_uuid)
            except ValueError:
                try:
                    gh_id = int(repo_ref)
                    repo_stmt = repo_stmt.where(
                        (Repository.github_repo_id == gh_id) | (Repository.full_name == str(repo_ref))
                    )
                except ValueError:
                    repo_stmt = repo_stmt.where(Repository.full_name == str(repo_ref))
            result = await db.execute(repo_stmt)
            resolved_repo = result.scalar_one_or_none()
            if resolved_repo and resolved_repo.webhook_secret_encrypted:
                target_secret = decrypt_token(resolved_repo.webhook_secret_encrypted)

    if not target_secret:
        repo_ref = (
            repo_identifier
            or x_repository_id
            or x_github_hook_target_id
            or request.query_params.get("repo_id")
            or request.query_params.get("repo")
        )
        if repo_ref and not resolved_repo:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Repository not connected to database."
            )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Webhook signing secret not configured."
        )

    # 4. Raw body HMAC signature verification FIRST - before any JSON parsing
    if not verify_signature(body, x_hub_signature_256, target_secret):
        logger.warning("Webhook HMAC signature verification failed.")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="HMAC signature verification failed."
        )

    # 5. Parse and validate JSON structure ONLY AFTER signature is verified
    try:
        payload = json.loads(body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Malformed JSON payload.")

    if not isinstance(payload, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON: expected an object.")

    # 6. Resolve connected repository record if not already resolved
    if not resolved_repo:
        repo_data = payload.get("repository")
        if not isinstance(repo_data, dict):
            logger.warning("Received webhook event '%s' missing repository metadata.", x_github_delivery)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Missing repository metadata in payload."
            )

        repo_name = repo_data.get("full_name")
        if not repo_name or not isinstance(repo_name, str):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Missing repository full_name in payload."
            )

        result = await db.execute(
            select(Repository)
            .options(joinedload(Repository.user), selectinload(Repository.rules))
            .where(Repository.full_name == repo_name)
        )
        resolved_repo = result.scalar_one_or_none()
        if not resolved_repo:
            logger.warning("Received event for unconnected repository '%s'.", repo_name)
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Repository not connected to database."
            )

    repo = resolved_repo
    repo_name = repo.full_name

    # 6. Delivery deduplication
    try:
        parsed_delivery_id = _uuid_module.UUID(x_github_delivery)
    except Exception:
        parsed_delivery_id = _uuid_module.uuid5(_uuid_module.NAMESPACE_DNS, x_github_delivery)

    evt_check = await db.execute(
        select(WebhookEvent).where(WebhookEvent.delivery_id == parsed_delivery_id)
    )
    existing_event = evt_check.scalar_one_or_none()
    if existing_event:
        logger.info("Webhook delivery ID '%s' already ingested. Skipping duplicate.", x_github_delivery)
        response.status_code = status.HTTP_200_OK
        return {"detail": "Webhook event delivery duplicate, skipped processing.", "status": "deduplicated"}

    action = payload.get("action")

    # 7. Persist event BEFORE acknowledgement
    new_event = WebhookEvent(
        repository_id=repo.id,
        delivery_id=parsed_delivery_id,
        event_type=x_github_event,
        action=action,
        payload=payload,
        status="pending",
        retry_count=0
    )
    db.add(new_event)
    try:
        await db.commit()
        await db.refresh(new_event)
    except IntegrityError:
        await db.rollback()
        logger.info(
            "Webhook delivery ID '%s' duplicate detected via race condition (IntegrityError). Returning deduplicated.",
            x_github_delivery
        )
        response.status_code = status.HTTP_200_OK
        return {"detail": "Webhook event delivery duplicate, skipped processing.", "status": "deduplicated"}

    await stream_broker.broadcast("webhook:ingested", {
        "event_id": str(new_event.id),
        "delivery_id": str(x_github_delivery),
        "event_type": x_github_event,
        "action": action,
        "repository": repo_name
    }, user_id=str(repo.user_id))

    # 8. Dispatch processing: eliminate dual execution
    if x_github_event in ("issues", "pull_request"):
        if settings.EXECUTE_INLINE:
            # Inline execution (e.g. serverless Vercel function)
            from backend.app.services.event_processor import process_webhook_event
            try:
                await process_webhook_event(
                    event_id=str(new_event.id),
                    db=db,
                    event=new_event,
                    repository=repo,
                    owner_user=repo.user
                )
            except Exception as proc_err:
                logger.error("Failed processing event inline: %s", proc_err, exc_info=True)
            queue_backend = "inline"
        else:
            # Asynchronous background worker execution with transactional outbox guarantee
            try:
                await event_queue.enqueue(
                    event_id=str(new_event.id),
                    delivery_id=str(x_github_delivery),
                    payload_summary={
                        "event_type": x_github_event,
                        "action": action,
                        "repo": repo_name
                    }
                )
            except Exception as enqueue_err:
                logger.warning(
                    "Direct queue dispatch failed for event %s: %s. Event is safely committed to DB; recovery scan will process it.",
                    new_event.id, enqueue_err
                )
            queue_backend = event_queue.metrics["backend"]

        return {
            "detail": "Webhook event accepted for processing.",
            "event_id": str(new_event.id),
            "delivery_id": str(x_github_delivery),
            "queue_backend": queue_backend
        }
    else:
        new_event.status = "completed"
        await db.commit()
        return {"detail": f"Webhook event type '{x_github_event}' ingested. No rule actions executed."}
