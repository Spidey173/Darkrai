from datetime import datetime
from typing import Optional
from uuid import UUID
from pydantic import BaseModel, ConfigDict, field_validator

from backend.app.utils.slack_url import validate_slack_webhook_url


def _validate_optional_slack_url(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    stripped = value.strip()
    if not stripped:
        return None
    return validate_slack_webhook_url(stripped)


class RepositoryConnect(BaseModel):
    """Payload to connect a new GitHub repository."""
    github_repo_id: int
    name: str
    owner: str
    full_name: str
    slack_webhook_url: Optional[str] = None

    @field_validator("slack_webhook_url")
    @classmethod
    def check_slack_webhook_url(cls, value: Optional[str]) -> Optional[str]:
        return _validate_optional_slack_url(value)


class RepositoryResponse(BaseModel):
    """Schema representing connected repository details returned to dashboard."""
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    github_repo_id: int
    name: str
    owner: str
    full_name: str
    is_active: bool
    webhook_id: Optional[int] = None
    has_slack_webhook: bool = False
    slack_webhook_url: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class RepositorySlackWebhookUpdate(BaseModel):
    """Payload to safely update, rotate, or clear repository Slack webhook credential."""
    slack_webhook_url: Optional[str] = None

    @field_validator("slack_webhook_url")
    @classmethod
    def check_slack_webhook_url(cls, value: Optional[str]) -> Optional[str]:
        return _validate_optional_slack_url(value)


class GitHubRepoResponse(BaseModel):
    """Schema representing repository options fetched directly from GitHub API."""
    github_repo_id: int
    name: str
    owner: str
    full_name: str
    description: Optional[str] = None
    private: bool
