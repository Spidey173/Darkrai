import logging
from typing import List
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.api.deps import get_db, get_current_user
from backend.app.core.config import settings
from backend.app.models.user import User
from backend.app.models.repository import Repository
from backend.app.schemas.repository import (
    RepositoryConnect,
    RepositoryResponse,
    RepositorySlackWebhookUpdate,
    GitHubRepoResponse,
)
from backend.app.services.encryption import encrypt_token, decrypt_token
from backend.app.services.github_client import GitHubClient

logger = logging.getLogger("app.api.v1.repos")
router = APIRouter()

@router.get("/github", response_model=List[GitHubRepoResponse])
async def list_github_repositories(
    current_user: User = Depends(get_current_user)
) -> List[dict]:
    """Queries GitHub REST API to list repositories owned by the current authenticated user."""
    github_token = decrypt_token(current_user.github_access_token_encrypted)
    try:
        raw_repos = await GitHubClient.list_user_repos(github_token)
        
        parsed_repos = []
        for repo in raw_repos:
            parsed_repos.append({
                "github_repo_id": repo["id"],
                "name": repo["name"],
                "owner": repo["owner"]["login"],
                "full_name": repo["full_name"],
                "description": repo.get("description"),
                "private": repo["private"],
            })
        return parsed_repos
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to query user GitHub repos: %s", str(e), exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to retrieve repositories from GitHub API."
        )

@router.get("", response_model=List[RepositoryResponse])
async def list_connected_repositories(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
) -> List[Repository]:
    """Returns connected repositories currently monitored in Postgres for the current user."""
    result = await db.execute(
        select(Repository).where(Repository.user_id == current_user.id)
    )
    return list(result.scalars().all())

@router.post("/connect", response_model=RepositoryResponse, status_code=status.HTTP_201_CREATED)
async def connect_repository(
    payload: RepositoryConnect,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
) -> Repository:
    """Verifies GitHub repository ownership/access and saves repository connection details."""
    # 1. Verify ownership / write permissions against GitHub API
    github_token = decrypt_token(current_user.github_access_token_encrypted)
    try:
        gh_repo = await GitHubClient.verify_repo_access(github_token, payload.owner, payload.name)
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed verifying GitHub repo access for %s: %s", payload.full_name, str(e), exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to verify repository access with GitHub API."
        )

    if gh_repo.get("id") != payload.github_repo_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Repository ID does not match GitHub metadata."
        )

    canonical_name = gh_repo.get("name") or payload.name
    canonical_owner = (
        gh_repo.get("owner", {}).get("login")
        if isinstance(gh_repo.get("owner"), dict)
        else None
    ) or payload.owner
    canonical_full_name = gh_repo.get("full_name") or payload.full_name

    # 2. Prevent duplicate connections
    dup_result = await db.execute(
        select(Repository).where(Repository.github_repo_id == payload.github_repo_id)
    )
    if dup_result.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Repository is already connected."
        )

    # 3. Encrypt Slack Webhook if provided
    encrypted_slack_url = None
    if payload.slack_webhook_url and payload.slack_webhook_url.strip():
        encrypted_slack_url = encrypt_token(payload.slack_webhook_url.strip())

    # 4. Save connected repository record (global GITHUB_WEBHOOK_SECRET is used for webhook registration & verification)
    new_repo = Repository(
        user_id=current_user.id,
        github_repo_id=payload.github_repo_id,
        name=canonical_name,
        owner=canonical_owner,
        full_name=canonical_full_name,
        is_active=False,  # Start inactive until webhook registration is enabled
        webhook_secret_encrypted=None,
        slack_webhook_url_encrypted=encrypted_slack_url
    )
    db.add(new_repo)
    await db.commit()
    await db.refresh(new_repo)
    return new_repo

@router.patch("/{id}/slack-webhook", response_model=RepositoryResponse)
async def update_repository_slack_webhook(
    id: UUID,
    payload: RepositorySlackWebhookUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
) -> Repository:
    """Safely configure, rotate, or clear repository Slack webhook credential."""
    result = await db.execute(
        select(Repository).where(Repository.id == id, Repository.user_id == current_user.id)
    )
    repo = result.scalar_one_or_none()
    if not repo:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")

    if payload.slack_webhook_url and payload.slack_webhook_url.strip():
        repo.slack_webhook_url_encrypted = encrypt_token(payload.slack_webhook_url.strip())
    else:
        repo.slack_webhook_url_encrypted = None

    await db.commit()
    await db.refresh(repo)
    return repo

@router.post("/{id}/enable", response_model=RepositoryResponse)
async def enable_repository_bot(
    id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
) -> Repository:
    """Registers callback webhook on GitHub API and activates monitoring status."""
    result = await db.execute(
        select(Repository).where(Repository.id == id, Repository.user_id == current_user.id)
    )
    repo = result.scalar_one_or_none()
    if not repo:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")

    if repo.is_active and repo.webhook_id:
        return repo

    webhook_secret = (settings.GITHUB_WEBHOOK_SECRET or "").strip()
    if not webhook_secret:
        logger.error("Cannot register GitHub webhook: GITHUB_WEBHOOK_SECRET is not configured.")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Webhook signing secret not configured."
        )

    github_token = decrypt_token(current_user.github_access_token_encrypted)

    try:
        # Create webhook on GitHub using the canonical global signing secret
        hook_id = await GitHubClient.create_webhook(
            github_token, repo.owner, repo.name, webhook_secret
        )
        
        repo.webhook_id = hook_id
        repo.is_active = True
        await db.commit()
        await db.refresh(repo)
        return repo

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to enable repository bot: %s", str(e), exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to enable bot on GitHub."
        )

@router.post("/{id}/disable", response_model=RepositoryResponse)
async def disable_repository_bot(
    id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
) -> Repository:
    """Deletes callback webhook on GitHub API and deactivates monitoring status."""
    result = await db.execute(
        select(Repository).where(Repository.id == id, Repository.user_id == current_user.id)
    )
    repo = result.scalar_one_or_none()
    if not repo:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")

    if not repo.is_active:
        return repo

    github_token = decrypt_token(current_user.github_access_token_encrypted)

    try:
        # Remove webhook from GitHub
        if repo.webhook_id:
            await GitHubClient.delete_webhook(
                github_token, repo.owner, repo.name, repo.webhook_id
            )
        
        repo.webhook_id = None
        repo.is_active = False
        await db.commit()
        await db.refresh(repo)
        return repo

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to disable repository bot: %s", str(e), exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to disable bot on GitHub."
        )

@router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT)
async def disconnect_repository(
    id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
) -> None:
    """Disconnects a repository, removes its webhook on GitHub, and deletes it from database."""
    result = await db.execute(
        select(Repository).where(Repository.id == id, Repository.user_id == current_user.id)
    )
    repo = result.scalar_one_or_none()
    if not repo:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found.")

    # Try to delete webhook from GitHub if active and exists
    if repo.is_active and repo.webhook_id:
        github_token = decrypt_token(current_user.github_access_token_encrypted)
        try:
            await GitHubClient.delete_webhook(
                github_token, repo.owner, repo.name, repo.webhook_id
            )
        except Exception as e:
            logger.warning("Failed to delete webhook from GitHub during repository disconnect: %s", str(e))

    await db.delete(repo)
    await db.commit()
    return None

