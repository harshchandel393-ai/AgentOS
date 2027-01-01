import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.core.security import create_access_token, hash_password
from app.models.audit_event import AuditEvent
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.user import User


async def create_user(db_session, *, organization=None, role="viewer"):
    user = User(
        full_name="Membership Tester",
        email=f"membership-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )
    db_session.add(user)
    await db_session.flush()

    membership = None

    if organization is not None:
        membership = OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role=role,
            is_active=True,
        )
        db_session.add(membership)
        await db_session.flush()

    return user, membership


async def setup_organization(db_session):
    organization = Organization(
        name="Membership Organization",
        slug=f"membership-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()

    owner, owner_membership = await create_user(
        db_session, organization=organization, role="owner"
    )
    admin, admin_membership = await create_user(
        db_session, organization=organization, role="admin"
    )
    approver, approver_membership = await create_user(
        db_session, organization=organization, role="approver"
    )
    developer, developer_membership = await create_user(
        db_session, organization=organization, role="developer"
    )
    viewer, viewer_membership = await create_user(
        db_session, organization=organization, role="viewer"
    )
    outsider, _ = await create_user(db_session)

    return SimpleNamespace(
        organization=organization,
        owner=owner,
        owner_membership=owner_membership,
        admin=admin,
        admin_membership=admin_membership,
        approver=approver,
        approver_membership=approver_membership,
        developer=developer,
        developer_membership=developer_membership,
        viewer=viewer,
        viewer_membership=viewer_membership,
        outsider=outsider,
    )


def auth_headers(user_id):
    token = create_access_token(subject=str(user_id))
    return {"Authorization": f"Bearer {token}"}


def members_url(organization_id, *suffix):
    base = f"/api/v1/organizations/{organization_id}/members"
    if suffix:
        base = f"{base}/{'/'.join(str(part) for part in suffix)}"
    return base


async def audit_types(db_session, organization_id):
    result = await db_session.scalars(
        select(AuditEvent.event_type).where(
            AuditEvent.organization_id == organization_id
        )
    )
    return list(result.all())


# ---------------------------------------------------------------------------
# Listing
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_viewer_can_list_members(client, db_session):
    ctx = await setup_organization(db_session)

    response = await client.get(
        members_url(ctx.organization.id),
        headers=auth_headers(ctx.viewer.id),
    )

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 5
    assert {item["role"] for item in body} == {
        "owner",
        "admin",
        "approver",
        "developer",
        "viewer",
    }
    for item in body:
        assert item["organization_id"] == str(ctx.organization.id)
        # Sensitive credential fields must never be serialized.
        assert "hashed_password" not in item
        assert "password" not in item


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "role",
    ["owner", "admin", "approver", "developer", "viewer"],
)
async def test_every_role_can_list_members(client, db_session, role):
    organization = Organization(
        name=f"List Role Org {role}",
        slug=f"list-role-{role}-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()
    member, _ = await create_user(db_session, organization=organization, role=role)

    response = await client.get(
        members_url(organization.id),
        headers=auth_headers(member.id),
    )

    assert response.status_code == 200
    assert response.json()[0]["role"] == role


@pytest.mark.asyncio
async def test_list_members_requires_authentication(client, db_session):
    ctx = await setup_organization(db_session)

    response = await client.get(members_url(ctx.organization.id))

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_non_member_cannot_list_members(client, db_session):
    ctx = await setup_organization(db_session)

    response = await client.get(
        members_url(ctx.organization.id),
        headers=auth_headers(ctx.outsider.id),
    )

    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Invitations
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_admin_can_invite_registered_user_as_viewer(client, db_session):
    ctx = await setup_organization(db_session)
    invitee, _ = await create_user(db_session)

    response = await client.post(
        members_url(ctx.organization.id),
        json={"email": invitee.email, "role": "viewer"},
        headers=auth_headers(ctx.admin.id),
    )

    assert response.status_code == 201
    body = response.json()
    assert body["user_id"] == str(invitee.id)
    assert body["role"] == "viewer"
    assert body["is_active"] is True


@pytest.mark.asyncio
async def test_admin_can_invite_developer_and_approver(client, db_session):
    ctx = await setup_organization(db_session)
    developer_invitee, _ = await create_user(db_session)
    approver_invitee, _ = await create_user(db_session)

    developer_response = await client.post(
        members_url(ctx.organization.id),
        json={"email": developer_invitee.email, "role": "developer"},
        headers=auth_headers(ctx.admin.id),
    )
    approver_response = await client.post(
        members_url(ctx.organization.id),
        json={"email": approver_invitee.email, "role": "approver"},
        headers=auth_headers(ctx.admin.id),
    )

    assert developer_response.status_code == 201
    assert developer_response.json()["role"] == "developer"
    assert approver_response.status_code == 201
    assert approver_response.json()["role"] == "approver"


@pytest.mark.asyncio
async def test_owner_can_invite_admin(client, db_session):
    ctx = await setup_organization(db_session)
    invitee, _ = await create_user(db_session)

    response = await client.post(
        members_url(ctx.organization.id),
        json={"email": invitee.email, "role": "admin"},
        headers=auth_headers(ctx.owner.id),
    )

    assert response.status_code == 201
    assert response.json()["role"] == "admin"


@pytest.mark.asyncio
async def test_admin_cannot_invite_admin(client, db_session):
    ctx = await setup_organization(db_session)
    invitee, _ = await create_user(db_session)

    response = await client.post(
        members_url(ctx.organization.id),
        json={"email": invitee.email, "role": "admin"},
        headers=auth_headers(ctx.admin.id),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["approver", "developer", "viewer"])
async def test_non_manager_roles_cannot_invite(client, db_session, role):
    organization = Organization(
        name=f"Invite Role Org {role}",
        slug=f"invite-role-{role}-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()
    actor, _ = await create_user(db_session, organization=organization, role=role)
    invitee, _ = await create_user(db_session)

    response = await client.post(
        members_url(organization.id),
        json={"email": invitee.email, "role": "viewer"},
        headers=auth_headers(actor.id),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_invite_unknown_email_returns_404(client, db_session):
    ctx = await setup_organization(db_session)

    response = await client.post(
        members_url(ctx.organization.id),
        json={"email": "nobody@example.com", "role": "viewer"},
        headers=auth_headers(ctx.admin.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_invite_existing_member_returns_409(client, db_session):
    ctx = await setup_organization(db_session)

    response = await client.post(
        members_url(ctx.organization.id),
        json={"email": ctx.viewer.email, "role": "viewer"},
        headers=auth_headers(ctx.admin.id),
    )

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_invite_rejects_invalid_role(client, db_session):
    ctx = await setup_organization(db_session)
    invitee, _ = await create_user(db_session)

    response = await client.post(
        members_url(ctx.organization.id),
        json={"email": invitee.email, "role": "owner"},
        headers=auth_headers(ctx.owner.id),
    )

    # "owner" is not an accepted invitation role at the schema boundary.
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# Role changes
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_owner_can_promote_developer_to_admin(client, db_session):
    ctx = await setup_organization(db_session)

    response = await client.patch(
        members_url(ctx.organization.id, ctx.developer_membership.id),
        json={"role": "admin"},
        headers=auth_headers(ctx.owner.id),
    )

    assert response.status_code == 200
    assert response.json()["role"] == "admin"

    await db_session.refresh(ctx.developer_membership)
    assert ctx.developer_membership.role == "admin"
    assert "membership.role_changed" in await audit_types(
        db_session, ctx.organization.id
    )


@pytest.mark.asyncio
async def test_admin_can_change_viewer_to_developer(client, db_session):
    ctx = await setup_organization(db_session)

    response = await client.patch(
        members_url(ctx.organization.id, ctx.viewer_membership.id),
        json={"role": "developer"},
        headers=auth_headers(ctx.admin.id),
    )

    assert response.status_code == 200
    assert response.json()["role"] == "developer"


@pytest.mark.asyncio
async def test_admin_cannot_grant_admin_role(client, db_session):
    ctx = await setup_organization(db_session)

    response = await client.patch(
        members_url(ctx.organization.id, ctx.developer_membership.id),
        json={"role": "admin"},
        headers=auth_headers(ctx.admin.id),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_admin_cannot_grant_owner_role(client, db_session):
    ctx = await setup_organization(db_session)

    response = await client.patch(
        members_url(ctx.organization.id, ctx.developer_membership.id),
        json={"role": "owner"},
        headers=auth_headers(ctx.admin.id),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_admin_cannot_change_peer_admin_role(client, db_session):
    ctx = await setup_organization(db_session)
    # The owner mints a second admin; the existing admin cannot then act on it.
    peer_invitee, _ = await create_user(db_session)
    promoted = await client.post(
        members_url(ctx.organization.id),
        json={"email": peer_invitee.email, "role": "admin"},
        headers=auth_headers(ctx.owner.id),
    )
    assert promoted.status_code == 201
    peer_membership_id = promoted.json()["id"]

    response = await client.patch(
        members_url(ctx.organization.id, peer_membership_id),
        json={"role": "viewer"},
        headers=auth_headers(ctx.admin.id),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_owner_cannot_be_demoted(client, db_session):
    ctx = await setup_organization(db_session)

    response = await client.patch(
        members_url(ctx.organization.id, ctx.owner_membership.id),
        json={"role": "viewer"},
        headers=auth_headers(ctx.admin.id),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_cannot_change_own_role(client, db_session):
    ctx = await setup_organization(db_session)

    response = await client.patch(
        members_url(ctx.organization.id, ctx.admin_membership.id),
        json={"role": "developer"},
        headers=auth_headers(ctx.admin.id),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["approver", "developer", "viewer"])
async def test_non_manager_roles_cannot_change_roles(client, db_session, role):
    organization = Organization(
        name=f"Change Role Org {role}",
        slug=f"change-role-{role}-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()
    actor, _ = await create_user(db_session, organization=organization, role=role)
    _target, target_membership = await create_user(
        db_session, organization=organization, role="viewer"
    )

    response = await client.patch(
        members_url(organization.id, target_membership.id),
        json={"role": "developer"},
        headers=auth_headers(actor.id),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_invalid_role_change_is_rejected(client, db_session):
    ctx = await setup_organization(db_session)

    response = await client.patch(
        members_url(ctx.organization.id, ctx.developer_membership.id),
        json={"role": "member"},
        headers=auth_headers(ctx.owner.id),
    )

    # "member" is not a role in the new matrix.
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_unknown_membership_returns_404(client, db_session):
    ctx = await setup_organization(db_session)

    response = await client.patch(
        members_url(ctx.organization.id, uuid.uuid4()),
        json={"role": "viewer"},
        headers=auth_headers(ctx.owner.id),
    )

    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Removal
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_owner_can_remove_developer(client, db_session):
    ctx = await setup_organization(db_session)

    response = await client.delete(
        members_url(ctx.organization.id, ctx.developer_membership.id),
        headers=auth_headers(ctx.owner.id),
    )

    assert response.status_code == 200
    assert response.json()["user_id"] == str(ctx.developer.id)

    remaining = await db_session.scalar(
        select(OrganizationMembership.id).where(
            OrganizationMembership.id == ctx.developer_membership.id
        )
    )
    assert remaining is None
    assert "membership.removed" in await audit_types(
        db_session, ctx.organization.id
    )


@pytest.mark.asyncio
async def test_admin_can_remove_viewer(client, db_session):
    ctx = await setup_organization(db_session)

    response = await client.delete(
        members_url(ctx.organization.id, ctx.viewer_membership.id),
        headers=auth_headers(ctx.admin.id),
    )

    assert response.status_code == 200
    assert response.json()["user_id"] == str(ctx.viewer.id)


@pytest.mark.asyncio
async def test_owner_cannot_be_removed(client, db_session):
    ctx = await setup_organization(db_session)

    response = await client.delete(
        members_url(ctx.organization.id, ctx.owner_membership.id),
        headers=auth_headers(ctx.admin.id),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_admin_cannot_remove_peer_admin(client, db_session):
    ctx = await setup_organization(db_session)
    peer_invitee, _ = await create_user(db_session)
    promoted = await client.post(
        members_url(ctx.organization.id),
        json={"email": peer_invitee.email, "role": "admin"},
        headers=auth_headers(ctx.owner.id),
    )
    assert promoted.status_code == 201
    peer_membership_id = promoted.json()["id"]

    response = await client.delete(
        members_url(ctx.organization.id, peer_membership_id),
        headers=auth_headers(ctx.admin.id),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_cannot_remove_self(client, db_session):
    ctx = await setup_organization(db_session)

    response = await client.delete(
        members_url(ctx.organization.id, ctx.admin_membership.id),
        headers=auth_headers(ctx.admin.id),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["approver", "developer", "viewer"])
async def test_non_manager_roles_cannot_remove_others(client, db_session, role):
    organization = Organization(
        name=f"Remove Role Org {role}",
        slug=f"remove-role-{role}-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(organization)
    await db_session.flush()
    actor, _ = await create_user(db_session, organization=organization, role=role)
    _target, target_membership = await create_user(
        db_session, organization=organization, role="viewer"
    )

    response = await client.delete(
        members_url(organization.id, target_membership.id),
        headers=auth_headers(actor.id),
    )

    assert response.status_code == 403


# ---------------------------------------------------------------------------
# Organization isolation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_membership_changes_are_organization_scoped(client, db_session):
    ctx = await setup_organization(db_session)

    other_organization = Organization(
        name="Other Membership Org",
        slug=f"other-membership-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(other_organization)
    await db_session.flush()
    _other_member, other_membership = await create_user(
        db_session, organization=other_organization, role="viewer"
    )

    # An owner of the first organization must not touch another org's member:
    # the service scopes the lookup by organization_id and returns 404.
    response = await client.patch(
        members_url(ctx.organization.id, other_membership.id),
        json={"role": "developer"},
        headers=auth_headers(ctx.owner.id),
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_list_members_is_organization_scoped(client, db_session):
    ctx = await setup_organization(db_session)

    other_organization = Organization(
        name="Isolated Membership Org",
        slug=f"isolated-membership-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(other_organization)
    await db_session.flush()
    await create_user(db_session, organization=other_organization, role="owner")

    response = await client.get(
        members_url(ctx.organization.id),
        headers=auth_headers(ctx.owner.id),
    )

    assert response.status_code == 200
    user_ids = {item["user_id"] for item in response.json()}
    assert str(ctx.owner.id) in user_ids
    assert len(user_ids) == 5
