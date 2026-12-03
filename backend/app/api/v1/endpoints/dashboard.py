import asyncio
import json
import logging
from typing import List, Dict, Any, Optional
from fastapi import APIRouter, Body, Depends, Query, WebSocket, WebSocketDisconnect, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.api.deps import get_db, get_current_user, get_current_user_ws
from backend.app.models.user import User
from backend.app.models.event import WebhookEvent
from backend.app.models.action_log import ActionLog
from backend.app.models.repository import Repository
from backend.app.schemas.dashboard import DLQReplayRequest
from backend.app.services.queue import event_queue
from backend.app.services.event_stream import stream_broker

logger = logging.getLogger("app.api.v1.dashboard")
router = APIRouter()

@router.get("/stats")
async def get_dashboard_stats(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
) -> Dict[str, Any]:
    repos_query = await db.execute(
        select(Repository.id).where(Repository.user_id == current_user.id)
    )
    repo_ids = [r for r, in repos_query.all()]
    
    if not repo_ids:
        return {
            "total_events": 0,
            "successful_events": 0,
            "failed_events": 0,
            "total_actions": 0,
            "active_repositories": 0
        }

    # Consolidated single query for total, completed, and failed/DLQ counts
    counts_query = await db.execute(
        select(
            func.count(WebhookEvent.id).label("total"),
            func.count(WebhookEvent.id).filter(WebhookEvent.status == "completed").label("successful"),
            func.count(WebhookEvent.id).filter(WebhookEvent.status.in_(["failed", "dlq"])).label("failed")
        ).where(WebhookEvent.repository_id.in_(repo_ids))
    )
    counts_row = counts_query.one()

    # Consolidated single query for total action logs across user's repositories
    actions_count_query = await db.execute(
        select(func.count(ActionLog.id))
        .join(WebhookEvent, ActionLog.webhook_event_id == WebhookEvent.id)
        .where(WebhookEvent.repository_id.in_(repo_ids))
    )
    total_actions = actions_count_query.scalar() or 0

    return {
        "total_events": counts_row.total or 0,
        "successful_events": counts_row.successful or 0,
        "failed_events": counts_row.failed or 0,
        "total_actions": total_actions,
        "active_repositories": len(repo_ids)
    }

@router.get("/events")
async def get_recent_events(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
) -> Dict[str, Any]:
    repos_query = await db.execute(
        select(Repository.id).where(Repository.user_id == current_user.id)
    )
    repo_ids = [r for r, in repos_query.all()]

    if not repo_ids:
        return {"events": [], "total": 0}

    total_query = await db.execute(
        select(func.count(WebhookEvent.id)).where(WebhookEvent.repository_id.in_(repo_ids))
    )
    total = total_query.scalar() or 0

    events_query = await db.execute(
        select(WebhookEvent)
        .options(selectinload(WebhookEvent.action_logs))
        .where(WebhookEvent.repository_id.in_(repo_ids))
        .order_by(WebhookEvent.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    events = events_query.scalars().all()

    serialized_events = []
    for event in events:
        serialized_events.append({
            "id": str(event.id),
            "delivery_id": str(event.delivery_id),
            "event_type": event.event_type,
            "action": event.action,
            "status": event.status,
            "retry_count": event.retry_count,
            "error_message": event.error_message,
            "created_at": event.created_at,
            "processed_at": event.processed_at,
            "actions": [
                {
                    "id": str(log.id),
                    "action_type": log.action_type,
                    "status": log.status,
                    "details": log.details,
                    "created_at": log.created_at
                } for log in event.action_logs
            ]
        })

    return {"events": serialized_events, "total": total}

@router.get("/queue")
async def get_queue_telemetry(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """
    Returns queue telemetry for the authenticated operator.

    Tenant-scoped metrics (`pending_events`, `dlq_events`, `queue_age_seconds`,
    `total_enqueued`, `total_processed`, `total_retries`, `total_dlq`, `alerts`)
    are queried from PostgreSQL strictly scoped to repositories owned by `current_user`.
    Instance-wide operational metrics (`worker_id`, `backend`, `redis_persistence`,
    `is_running`, `avg_latency_ms`, `p95_latency_ms`) are separated under `operational`
    and contain no cross-tenant event volume or queue activity.
    """
    repos_query = await db.execute(
        select(Repository.id).where(Repository.user_id == current_user.id)
    )
    repo_ids = [r for r, in repos_query.all()]
    return await event_queue.get_tenant_queue_stats(
        db=db,
        repo_ids=repo_ids,
        user_id=current_user.id,
    )

@router.post("/dlq/replay")
async def replay_dead_letter_events(
    payload: Optional[DLQReplayRequest] = Body(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Replays dead-letter queue events scoped strictly to the authenticated user's repositories."""
    repos_query = await db.execute(
        select(Repository.id).where(Repository.user_id == current_user.id)
    )
    repo_ids = [r for r, in repos_query.all()]

    event_ids = payload.event_ids if payload is not None else None
    replayed = await event_queue.replay_dlq(
        repo_ids=repo_ids,
        event_ids=event_ids,
        user_id=str(current_user.id),
    )
    return {
        "status": "success",
        "replayed_count": replayed,
        "message": f"Successfully requeued {replayed} dead-letter events for processing."
    }

@router.get("/logs")
async def get_recent_stream_logs(
    current_user: User = Depends(get_current_user)
) -> List[Dict[str, Any]]:
    """Returns recent stream logs scoped to the authenticated user."""
    return stream_broker.get_recent_events(user_id=str(current_user.id))

@router.get("/stream")
async def sse_event_stream(
    current_user: User = Depends(get_current_user)
):
    """Authenticated SSE stream emitting user-tenant event activity."""
    async def event_generator():
        q = await stream_broker.register_sse_subscriber(user_id=str(current_user.id))
        try:
            while True:
                try:
                    data = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield f"data: {json.dumps(data)}\n\n"
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            await stream_broker.unregister_sse_subscriber(q)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )

@router.websocket("/ws")
async def websocket_event_stream(websocket: WebSocket):
    """Authenticated WebSocket stream restricted to the authenticated user."""
    try:
        user = await get_current_user_ws(websocket)
    except Exception as auth_err:
        logger.warning("WebSocket authentication failed: %s", auth_err)
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await websocket.accept()
    await stream_broker.register_websocket(websocket, user_id=str(user.id))
    try:
        while True:
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_text(json.dumps({"type": "pong"}))
    except WebSocketDisconnect:
        await stream_broker.unregister_websocket(websocket)
    except Exception as exc:
        logger.debug("WebSocket terminated: %s", exc)
        await stream_broker.unregister_websocket(websocket)

