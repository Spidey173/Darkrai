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
async def github_webhook_receiver(
    request: Request,
    response: Response,
    x_github_event: str = Header(...),
    x_github_delivery: str = Header(...),
    x_hub_signature_256: str = Header(...),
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

    # 3. Canonical global signing secret validation on raw bytes FIRST
    target_secret = settings.GITHUB_WEBHOOK_SECRET
    if not target_secret or not target_secret.strip():
        logger.error("Webhook signing secret (GITHUB_WEBHOOK_SECRET) not configured on server.")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Webhook signing secret not configured."
        )

    # 4. Raw body HMAC signature verification FIRST - before any JSON parsing or DB query
    if not verify_signature(body, x_hub_signature_256, target_secret.strip()):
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

    # 6. Resolve connected repository record from validated payload
    repo_data = payload.get("repository")
    if not isinstance(repo_data, dict):
        logger.warning("Received webhook event '%s' missing repository metadata.", x_github_delivery)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing repository metadata in payload."
        )

    repo_github_id = repo_data.get("id")
    repo_name = repo_data.get("full_name")
    has_valid_id = isinstance(repo_github_id, int) and not isinstance(repo_github_id, bool)
    has_valid_name = isinstance(repo_name, str) and bool(repo_name.strip())

    if not has_valid_id and not has_valid_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing repository identifier in payload."
        )

    resolved_repo = None
    if has_valid_id:
        id_result = await db.execute(
            select(Repository)
            .options(joinedload(Repository.user), selectinload(Repository.rules))
            .where(Repository.github_repo_id == repo_github_id)
        )
        resolved_repo = id_result.scalar_one_or_none()

    if not resolved_repo and has_valid_name:
        name_result = await db.execute(
            select(Repository)
            .options(joinedload(Repository.user), selectinload(Repository.rules))
            .where(Repository.full_name == repo_name)
        )
        resolved_repo = name_result.scalars().first()

    if not resolved_repo:
        logger.warning(
            "Received event for unconnected repository (id=%s, full_name=%s).",
            repo_github_id, repo_name
        )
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
            # Inline synchronous execution (when EXECUTE_INLINE=true)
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
            # Asynchronous background worker execution with queue backpressure protection
            queue_depth = await event_queue.get_queue_depth()
            if queue_depth >= settings.MAX_QUEUE_DEPTH:
                logger.warning(
                    "Queue depth (%d) reached MAX_QUEUE_DEPTH (%d). Shedding live enqueue for event %s; event safely committed to DB for recovery scanner.",
                    queue_depth, settings.MAX_QUEUE_DEPTH, new_event.id
                )
                queue_backend = "db_backpressure"
            else:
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
