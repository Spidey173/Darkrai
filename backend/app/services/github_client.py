import asyncio
import logging
from typing import List, Dict, Any, Optional
import httpx
from fastapi import HTTPException, status
from backend.app.core.config import settings

logger = logging.getLogger("app.services.github_client")

class GitHubClient:
    """Service client for making outbound API requests to GitHub REST APIs with rate limit backoff."""

    @staticmethod
    def _headers(access_token: str) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "Darkrai-App",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    @classmethod
    async def _request_with_backoff(
        cls,
        method: str,
        url: str,
        headers: Dict[str, str],
        json: Any = None,
        timeout: float = 15.0,
        max_retries: int = 3
    ) -> httpx.Response:
        """Executes an HTTP request with automatic exponential backoff for 429 and rate limits."""
        async with httpx.AsyncClient(timeout=timeout) as client:
            for attempt in range(max_retries):
                try:
                    response = await client.request(method, url, headers=headers, json=json)
                except httpx.RequestError as exc:
                    if attempt == max_retries - 1:
                        raise
                    delay = 0.5 * (2 ** attempt)
                    await asyncio.sleep(delay)
                    continue

                is_rate_limited = (
                    response.status_code == 429
                    or (response.status_code == 403 and "rate limit" in response.text.lower())
                )
                if is_rate_limited and attempt < max_retries - 1:
                    retry_after = response.headers.get("Retry-After")
                    try:
                        delay = min(float(retry_after), 10.0) if retry_after else 0.5 * (2 ** attempt)
                    except (ValueError, TypeError):
                        delay = 0.5 * (2 ** attempt)
                    logger.warning(
                        "GitHub API rate limit encountered on %s. Backing off for %.2fs (attempt %d/%d)",
                        url, delay, attempt + 1, max_retries
                    )
                    await asyncio.sleep(delay)
                    continue

                return response
            return response

    @classmethod
    async def list_user_repos(cls, access_token: str) -> List[Dict[str, Any]]:
        """Lists repositories where the user has administrative or push access."""
        url = "https://api.github.com/user/repos?per_page=100&sort=updated"
        response = await cls._request_with_backoff("GET", url, headers=cls._headers(access_token))
        if response.status_code != 200:
            logger.error("Failed to fetch user repositories from GitHub: %s", response.text)
            raise HTTPException(
                status_code=response.status_code,
                detail="Failed to retrieve repositories from GitHub API."
            )
        return response.json()

    @classmethod
    async def verify_repo_access(cls, access_token: str, owner: str, repo: str) -> Dict[str, Any]:
        """Verifies the authenticated user has write/admin access to the target GitHub repository."""
        url = f"https://api.github.com/repos/{owner}/{repo}"
        response = await cls._request_with_backoff("GET", url, headers=cls._headers(access_token))
        if response.status_code in (401, 403, 404):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to connect this GitHub repository."
            )
        if response.status_code != 200:
            logger.error("Failed to verify GitHub repository %s/%s: %s", owner, repo, response.text)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Failed to verify repository access with GitHub API."
            )
        data = response.json()
        permissions = data.get("permissions")
        if isinstance(permissions, dict) and not (
            permissions.get("admin") or permissions.get("maintain") or permissions.get("push")
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Admin or push access on the GitHub repository is required to connect it."
            )
        return data

    @classmethod
    async def create_webhook(cls, access_token: str, owner: str, repo: str, secret: str) -> int:
        """Registers a repository webhook callback on GitHub for issues and pull requests."""
        url = f"https://api.github.com/repos/{owner}/{repo}/hooks"
        
        base_url = settings.WEBHOOK_BASE_URL.rstrip("/")
        webhook_target = f"{base_url}/api/v1/webhooks/github"
        
        payload = {
            "name": "web",
            "active": True,
            "events": ["issues", "pull_request"],
            "config": {
                "url": webhook_target,
                "content_type": "json",
                "secret": secret,
                "insecure_ssl": "0"
            }
        }

        response = await cls._request_with_backoff("POST", url, headers=cls._headers(access_token), json=payload)
        if response.status_code == 201:
            data = response.json()
            return data["id"]
        
        # If 422 returned (e.g. hook already exists), look up existing hook ID
        if response.status_code == 422:
            logger.info("Hook creation returned 422, querying existing webhooks...")
            hooks_resp = await cls._request_with_backoff("GET", url, headers=cls._headers(access_token))
            if hooks_resp.status_code == 200:
                for hook in hooks_resp.json():
                    if hook.get("config", {}).get("url") == webhook_target:
                        logger.info("Matched existing webhook ID: %s", hook["id"])
                        return hook["id"]

        logger.error("Failed to register webhook on GitHub: %s", response.text)
        error_detail = response.text
        try:
            err_json = response.json()
            msg = err_json.get("message", "")
            errs = err_json.get("errors", [])
            if errs and isinstance(errs, list):
                err_msg = ", ".join([e.get("message", "") for e in errs if "message" in e])
                error_detail = f"{msg}: {err_msg}"
            elif msg:
                error_detail = msg
        except Exception:
            pass

        raise HTTPException(
            status_code=response.status_code,
            detail=f"GitHub hook registration failed: {error_detail}"
        )

    @classmethod
    async def delete_webhook(cls, access_token: str, owner: str, repo: str, hook_id: int) -> None:
        """Removes a repository webhook from GitHub."""
        url = f"https://api.github.com/repos/{owner}/{repo}/hooks/{hook_id}"
        response = await cls._request_with_backoff("DELETE", url, headers=cls._headers(access_token))
        if response.status_code not in (204, 404):
            logger.error("Failed to delete webhook from GitHub: %s", response.text)
            raise HTTPException(
                status_code=response.status_code,
                detail="Failed to remove repository webhook from GitHub API."
            )

    @classmethod
    async def add_label_to_issue(
        cls, access_token: str, owner: str, repo: str, issue_number: int, label: str
    ) -> List[Dict[str, Any]]:
        """Applies a label to a GitHub issue or pull request."""
        url = f"https://api.github.com/repos/{owner}/{repo}/issues/{issue_number}/labels"
        payload = {"labels": [label]}
        response = await cls._request_with_backoff("POST", url, headers=cls._headers(access_token), json=payload)
        if response.status_code != 200:
            logger.error("Failed to add label: %s", response.text)
            raise HTTPException(
                status_code=response.status_code,
                detail=f"Failed to add label via GitHub: {response.text}"
            )
        return response.json()

    @classmethod
    async def add_comment_to_issue(
        cls, access_token: str, owner: str, repo: str, issue_number: int, body: str
    ) -> Dict[str, Any]:
        """Creates a comment response on an issue or pull request."""
        url = f"https://api.github.com/repos/{owner}/{repo}/issues/{issue_number}/comments"
        payload = {"body": body}
        response = await cls._request_with_backoff("POST", url, headers=cls._headers(access_token), json=payload)
        if response.status_code != 201:
            logger.error("Failed to create issue comment: %s", response.text)
            raise HTTPException(
                status_code=response.status_code,
                detail=f"Failed to submit comment via GitHub: {response.text}"
            )
        return response.json()

    @classmethod
    async def fetch_pull_request_diff(cls, access_token: str, owner: str, repo: str, pull_number: int) -> str:
        """Fetches the raw unified diff for a pull request, checking for and logging diff truncation."""
        url = f"https://api.github.com/repos/{owner}/{repo}/pulls/{pull_number}"
        headers = cls._headers(access_token)
        headers["Accept"] = "application/vnd.github.v3.diff"

        response = await cls._request_with_backoff("GET", url, headers=headers)
        if response.status_code == 200:
            diff_body = response.text
            # Detect and log if GitHub truncated the diff
            is_truncated = (
                "truncated" in response.headers.get("link", "").lower()
                or response.headers.get("x-diff-truncated") == "true"
                or "diff suppressed" in diff_body.lower()
                or "diff too large" in diff_body.lower()
                or len(diff_body) >= 1024 * 1024
            )
            if is_truncated:
                logger.warning(
                    "Pull request diff is truncated by GitHub for %s/%s#%s (size=%d bytes).",
                    owner, repo, pull_number, len(diff_body)
                )
            return diff_body

        logger.warning("Failed to fetch PR diff: %s - status %d", response.text, response.status_code)
        return ""

    @classmethod
    async def fetch_pull_request_files(
        cls, access_token: str, owner: str, repo: str, pull_number: int
    ) -> List[Dict[str, Any]]:
        """Fetches list of changed files in a pull request from GitHub API."""
        url = f"https://api.github.com/repos/{owner}/{repo}/pulls/{pull_number}/files?per_page=100"
        response = await cls._request_with_backoff("GET", url, headers=cls._headers(access_token))
        if response.status_code == 200:
            return response.json()
        logger.warning(
            "Failed to fetch PR files for %s/%s#%s: %s (status %d)",
            owner, repo, pull_number, response.text, response.status_code
        )
        return []

    @classmethod
    async def fetch_file_content(
        cls, access_token: str, owner: str, repo: str, path: str, ref: str
    ) -> Optional[str]:
        """Fetches raw content of a file from GitHub at a specific git ref (e.g. head SHA)."""
        url = f"https://api.github.com/repos/{owner}/{repo}/contents/{path}?ref={ref}"
        headers = cls._headers(access_token)
        headers["Accept"] = "application/vnd.github.v3.raw"
        response = await cls._request_with_backoff("GET", url, headers=headers)
        if response.status_code == 200:
            return response.text
        logger.warning(
            "Failed to fetch file content for %s at %s in %s/%s: status %d",
            path, ref, owner, repo, response.status_code
        )
        return None

    @classmethod
    async def list_issue_comments(
        cls, access_token: str, owner: str, repo: str, issue_number: int
    ) -> List[Dict[str, Any]]:
        """Lists comments on an issue or pull request for idempotency reconciliation."""
        url = f"https://api.github.com/repos/{owner}/{repo}/issues/{issue_number}/comments?per_page=100"
        response = await cls._request_with_backoff("GET", url, headers=cls._headers(access_token))
        if response.status_code == 200:
            return response.json()
        logger.warning("Failed to list comments: %s (status %d)", response.text, response.status_code)
        return []

    @classmethod
    async def list_issue_labels(
        cls, access_token: str, owner: str, repo: str, issue_number: int
    ) -> List[str]:
        """Lists existing label names on an issue or pull request for idempotency reconciliation."""
        url = f"https://api.github.com/repos/{owner}/{repo}/issues/{issue_number}/labels"
        response = await cls._request_with_backoff("GET", url, headers=cls._headers(access_token))
        if response.status_code == 200:
            labels_data = response.json()
            return [l.get("name", "") if isinstance(l, dict) else str(l) for l in labels_data]
        logger.warning("Failed to list labels: %s (status %d)", response.text, response.status_code)
        return []

