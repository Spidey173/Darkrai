from typing import List, Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field


class DLQReplayRequest(BaseModel):
    """Validated request body for replaying dead-letter queue events."""

    model_config = ConfigDict(extra="forbid")

    event_ids: Optional[List[UUID]] = Field(
        default=None,
        max_length=100,
        description="Optional list of specific event UUIDs (max 100) to replay. Omit or set null to replay all eligible events for your repositories.",
    )
