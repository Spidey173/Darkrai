import asyncio
import ipaddress
import re
import socket
from urllib.parse import urlsplit

ALLOWED_SLACK_HOSTS = frozenset({"hooks.slack.com"})
SLACK_WEBHOOK_PATH_RE = re.compile(
    r"^/services/T[A-Za-z0-9]+/B[A-Za-z0-9]+/[A-Za-z0-9_-]{8,}$"
)


def validate_slack_webhook_url(url: str) -> str:
    """
    Validates that a Slack incoming webhook URL is strictly HTTPS, targets the
    official hooks.slack.com host without unexpected ports/userinfo/query, and
    matches Slack's /services/T.../B.../<token> path format.
    """
    if not isinstance(url, str):
        raise ValueError("Slack webhook URL must be a string.")

    cleaned = url.strip()
    if not cleaned:
        raise ValueError("Slack webhook URL cannot be empty.")

    if len(cleaned) > 512:
        raise ValueError("Slack webhook URL exceeds maximum allowed length.")

    if any(ch.isspace() for ch in cleaned):
        raise ValueError("Slack webhook URL must not contain whitespace.")

    parsed = urlsplit(cleaned)

    if parsed.scheme.lower() != "https":
        raise ValueError("Slack webhook URL must use HTTPS.")

    if parsed.username or parsed.password:
        raise ValueError("Slack webhook URL must not contain embedded credentials.")

    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise ValueError("Slack webhook URL is missing a valid hostname.")

    # Explicitly reject IP literals (IPv4/IPv6) even before host allowlist check
    try:
        ipaddress.ip_address(hostname)
        raise ValueError("Slack webhook URL must not target an IP address.")
    except ValueError as exc:
        if "must not target an IP address" in str(exc):
            raise

    if hostname not in ALLOWED_SLACK_HOSTS:
        raise ValueError(
            "Slack webhook URL must target https://hooks.slack.com/services/..."
        )

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Slack webhook URL contains an invalid port.") from exc

    if port is not None and port != 443:
        raise ValueError("Slack webhook URL must use the standard HTTPS port (443).")

    if not SLACK_WEBHOOK_PATH_RE.match(parsed.path):
        raise ValueError(
            "Slack webhook URL path must match /services/T.../B.../<token>."
        )

    if parsed.query or parsed.fragment:
        raise ValueError(
            "Slack webhook URL must not contain query parameters or fragments."
        )

    return cleaned


def _is_public_ip(ip_str: str) -> bool:
    """Returns True only if the resolved IP address is globally routable."""
    addr = ipaddress.ip_address(ip_str)
    return bool(
        addr.is_global
        and not addr.is_private
        and not addr.is_loopback
        and not addr.is_link_local
        and not addr.is_multicast
        and not addr.is_reserved
        and not addr.is_unspecified
    )


async def verify_slack_host_resolves_public(url: str) -> None:
    """
    Mitigates DNS rebinding and internal-network SSRF by confirming the webhook
    hostname resolves exclusively to globally routable public IP addresses.
    """
    parsed = urlsplit(url)
    hostname = (parsed.hostname or "").lower()
    if hostname not in ALLOWED_SLACK_HOSTS:
        raise ValueError("Slack webhook host is not permitted.")

    loop = asyncio.get_running_loop()
    try:
        addrinfo = await loop.getaddrinfo(
            hostname, 443, type=socket.SOCK_STREAM
        )
    except OSError as exc:
        raise ValueError("Unable to resolve Slack webhook host.") from exc

    if not addrinfo:
        raise ValueError("Slack webhook host did not resolve to any address.")

    for entry in addrinfo:
        sockaddr = entry[4]
        ip_str = sockaddr[0]
        if not _is_public_ip(ip_str):
            raise ValueError(
                "Blocked outbound Slack webhook request to non-public network address."
            )
