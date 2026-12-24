import re
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.user import User
from app.schemas.auth import UserRegister


def generate_organization_slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return f"{base or 'organization'}-{uuid.uuid4().hex[:8]}"


async def register_user(
    db: AsyncSession,
    user_data: UserRegister,
) -> User:
    email = str(user_data.email).strip().lower()

    existing_user = await db.scalar(
        select(User).where(User.email == email)
    )

    if existing_user:
        raise ValueError("An account with this email already exists.")

    try:
        user = User(
            full_name=user_data.full_name.strip(),
            email=email,
            hashed_password=hash_password(user_data.password),
        )

        organization = Organization(
            name=f"{user_data.full_name.strip()}'s Organization",
            slug=generate_organization_slug(user_data.full_name),
        )

        db.add_all([user, organization])
        await db.flush()

        membership = OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role="owner",
        )

        db.add(membership)
        await db.commit()
        await db.refresh(user)

        return user

    except Exception:
        await db.rollback()
        raise
