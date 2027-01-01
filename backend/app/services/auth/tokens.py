"""Rotating refresh-token issuance, rotation and revocation.

Only the SHA-256 hash of an opaque refresh token is stored. Rotation revokes
the presented token and issues a replacement; replaying a revoked token
revokes every active token for that user (chain invalidation). The error
raised to the caller is intentionally generic so it never reveals whether a
token existed, was expired, or was replayed.
"""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.refresh_token import RefreshToken


class RefreshError(Exception):
    """Raised when a refresh token cannot be exchanged for a new session."""


def generate_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _expires_at() -> datetime:
    return datetime.now(UTC) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)


async def _find_token(
    db: AsyncSession,
    token: str,
) -> RefreshToken | None:
    return await db.scalar(
        select(RefreshToken).where(
            RefreshToken.token_hash == hash_refresh_token(token)
        )
    )


async def issue_refresh_token(
    db: AsyncSession,
    *,
    user_id: UUID,
) -> str:
    """Mint a new refresh token for a user and return its plaintext value."""

    token = generate_refresh_token()

    db.add(
        RefreshToken(
            user_id=user_id,
            token_hash=hash_refresh_token(token),
            expires_at=_expires_at(),
        )
    )
    await db.commit()

    return token


async def revoke_all_for_user(
    db: AsyncSession,
    *,
    user_id: UUID,
) -> None:
    await db.execute(
        update(RefreshToken)
        .where(
            RefreshToken.user_id == user_id,
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=datetime.now(UTC))
    )


async def rotate_refresh_token(
    db: AsyncSession,
    *,
    presented_token: str,
) -> tuple[str, UUID]:
    """Exchange ``presented_token`` for a fresh refresh token.

    Returns ``(new_token, user_id)``. Raises ``RefreshError`` when the token is
    unknown, already revoked (replay), or expired. A replay revokes the whole
    active chain for the owner.
    """

    record = await _find_token(db, presented_token)

    if record is None:
        raise RefreshError("Refresh token could not be validated.")

    now = datetime.now(UTC)

    if record.revoked_at is not None:
        await revoke_all_for_user(db, user_id=record.user_id)
        await db.commit()
        raise RefreshError("Refresh token could not be validated.")

    if record.expires_at <= now:
        record.revoked_at = now
        await db.commit()
        raise RefreshError("Refresh token could not be validated.")

    new_token = generate_refresh_token()
    replacement = RefreshToken(
        user_id=record.user_id,
        token_hash=hash_refresh_token(new_token),
        expires_at=_expires_at(),
    )
    db.add(replacement)
    await db.flush()

    record.revoked_at = now
    record.replaced_by_id = replacement.id
    await db.commit()

    return new_token, record.user_id


async def revoke_refresh_token(
    db: AsyncSession,
    *,
    presented_token: str,
) -> bool:
    """Revoke a single refresh token. Idempotent.

    Returns ``True`` when an active token was revoked, ``False`` otherwise
    (unknown or already revoked).
    """

    record = await _find_token(db, presented_token)

    if record is None or record.revoked_at is not None:
        return False

    record.revoked_at = datetime.now(UTC)
    await db.commit()

    return True
