"""expand membership role matrix to owner/admin/approver/developer/viewer

Revision ID: f1a2b3c4d5e6
Revises: b2e8d3f5a7c1
Create Date: 2026-12-31 23:30:00.000000

Replaces the legacy ``owner``/``admin``/``member`` role allow-list with the
five-role RBAC matrix defined in Blueprint §6.2. Existing ``member``
memberships are migrated to the least-privileged role, ``viewer``, before the
new constraint is enforced. The column server default is aligned with the ORM
model (``viewer``).
"""
from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'f1a2b3c4d5e6'
down_revision: str | Sequence[str] | None = 'b2e8d3f5a7c1'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONSTRAINT_NAME = "ck_membership_valid_role"
TABLE_NAME = "organization_memberships"

NEW_ROLES = "('owner', 'admin', 'approver', 'developer', 'viewer')"
OLD_ROLES = "('owner', 'admin', 'member')"


def upgrade() -> None:
    """Widen the membership role allow-list to the five-role matrix."""

    op.drop_constraint(
        CONSTRAINT_NAME,
        TABLE_NAME,
        type_="check",
    )

    # Any membership still carrying the legacy ``member`` role (or any other
    # value) is demoted to the least-privileged role so the new constraint can
    # be applied without data loss.
    op.execute(
        "UPDATE organization_memberships "
        "SET role = 'viewer' "
        f"WHERE role NOT IN {NEW_ROLES}"
    )

    op.create_check_constraint(
        CONSTRAINT_NAME,
        TABLE_NAME,
        f"role IN {NEW_ROLES}",
    )

    op.alter_column(
        TABLE_NAME,
        "role",
        server_default="viewer",
    )


def downgrade() -> None:
    """Restore the legacy ``owner``/``admin``/``member`` allow-list."""

    op.drop_constraint(
        CONSTRAINT_NAME,
        TABLE_NAME,
        type_="check",
    )

    # Roles that did not exist before collapse back to the generic ``member``.
    op.execute(
        "UPDATE organization_memberships "
        "SET role = 'member' "
        "WHERE role IN ('approver', 'developer', 'viewer')"
    )

    op.create_check_constraint(
        CONSTRAINT_NAME,
        TABLE_NAME,
        f"role IN {OLD_ROLES}",
    )

    op.alter_column(
        TABLE_NAME,
        "role",
        server_default="member",
    )
