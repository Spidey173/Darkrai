import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select

# Ensure project root is on sys.path when invoked as `python3 -m backend.app.scripts.rotate_encryption_key`
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent.parent))

from backend.app.db.session import async_session_maker
from backend.app.models.repository import Repository
from backend.app.models.user import User

logger = logging.getLogger("app.scripts.rotate_encryption_key")


def validate_fernet_key(raw_key: str, label: str) -> Fernet:
    """Validates that a key is a well-formed 32-byte url-safe base64 Fernet key without logging it."""
    cleaned = (raw_key or "").strip()
    if not cleaned:
        raise ValueError(f"{label} is required and cannot be empty.")
    try:
        return Fernet(cleaned.encode("utf-8"))
    except Exception as exc:
        raise ValueError(
            f"{label} is not a valid Fernet key (expected 32-byte url-safe base64)."
        ) from exc


def _rotate_ciphertext(
    ciphertext: Optional[str],
    old_fernet: Fernet,
    new_fernet: Fernet,
    field_desc: str,
) -> Tuple[Optional[str], str]:
    """
    Decrypts a single encrypted column value with old_fernet and re-encrypts with new_fernet.
    If decryption with old_fernet fails with InvalidToken, checks whether the value is already
    encrypted under new_fernet (idempotent crash recovery). Raises ValueError if neither key
    can decrypt the value so transactions roll back cleanly without data corruption.
    """
    if not ciphertext:
        return ciphertext, "skipped_empty"

    raw_bytes = ciphertext.encode("utf-8")
    try:
        plaintext = old_fernet.decrypt(raw_bytes)
        rotated = new_fernet.encrypt(plaintext).decode("utf-8")
        return rotated, "rotated"
    except InvalidToken:
        # Check idempotency: already rotated with new_key?
        try:
            new_fernet.decrypt(raw_bytes)
            return ciphertext, "already_rotated"
        except InvalidToken as exc:
            raise ValueError(
                f"Failed to decrypt {field_desc} with either old or new encryption key. "
                "Aborting rotation to prevent data corruption."
            ) from exc


async def rotate_encryption_keys(
    old_key: str,
    new_key: str,
    *,
    dry_run: bool = False,
    session_factory: Optional[Any] = None,
) -> Dict[str, int]:
    """
    Atomically re-encrypts all Fernet-encrypted database fields from old_key to new_key.
    Supports idempotent re-runs and dry-run verification without committing changes.
    """
    if (old_key or "").strip() == (new_key or "").strip() and (old_key or "").strip():
        raise ValueError("New encryption key must be different from the old encryption key.")

    old_fernet = validate_fernet_key(old_key, "old_key")
    new_fernet = validate_fernet_key(new_key, "new_key")

    factory = session_factory or async_session_maker
    stats = {
        "users_scanned": 0,
        "repositories_scanned": 0,
        "fields_rotated": 0,
        "fields_already_rotated": 0,
        "fields_skipped_empty": 0,
    }

    async with factory() as session:
        try:
            users = (await session.execute(select(User))).scalars().all()
            for user in users:
                stats["users_scanned"] += 1
                for attr in ("github_access_token_encrypted", "github_refresh_token_encrypted"):
                    current_val = getattr(user, attr)
                    new_val, outcome = _rotate_ciphertext(
                        current_val, old_fernet, new_fernet, f"User({user.id}).{attr}"
                    )
                    if outcome == "rotated":
                        setattr(user, attr, new_val)
                        stats["fields_rotated"] += 1
                    elif outcome == "already_rotated":
                        stats["fields_already_rotated"] += 1
                    else:
                        stats["fields_skipped_empty"] += 1

            repos = (await session.execute(select(Repository))).scalars().all()
            for repo in repos:
                stats["repositories_scanned"] += 1
                for attr in ("webhook_secret_encrypted", "slack_webhook_url_encrypted"):
                    current_val = getattr(repo, attr)
                    new_val, outcome = _rotate_ciphertext(
                        current_val, old_fernet, new_fernet, f"Repository({repo.id}).{attr}"
                    )
                    if outcome == "rotated":
                        setattr(repo, attr, new_val)
                        stats["fields_rotated"] += 1
                    elif outcome == "already_rotated":
                        stats["fields_already_rotated"] += 1
                    else:
                        stats["fields_skipped_empty"] += 1

            if dry_run:
                await session.rollback()
            else:
                await session.commit()
        except Exception:
            await session.rollback()
            raise

    return stats


def _parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Safely rotate Fernet ENCRYPTION_KEY across all encrypted Darkrai database fields."
    )
    parser.add_argument(
        "--old-key",
        default=os.environ.get("OLD_ENCRYPTION_KEY", ""),
        help="Current Fernet encryption key (or set OLD_ENCRYPTION_KEY env var).",
    )
    parser.add_argument(
        "--new-key",
        default=os.environ.get("NEW_ENCRYPTION_KEY", ""),
        help="Target Fernet encryption key (or set NEW_ENCRYPTION_KEY env var).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate decryption and re-encryption across all rows without committing changes.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = _parse_args(argv)
    try:
        stats = asyncio.run(
            rotate_encryption_keys(args.old_key, args.new_key, dry_run=args.dry_run)
        )
        mode = "DRY RUN (no changes committed)" if args.dry_run else "COMMITTED"
        logger.info(
            "Encryption key rotation [%s]: users=%d, repositories=%d, rotated=%d, already_rotated=%d, empty=%d",
            mode,
            stats["users_scanned"],
            stats["repositories_scanned"],
            stats["fields_rotated"],
            stats["fields_already_rotated"],
            stats["fields_skipped_empty"],
        )
        return 0
    except Exception as exc:
        logger.error("Encryption key rotation failed: %s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
