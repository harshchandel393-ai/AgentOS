import uuid

import pytest
from pydantic import ValidationError

from app.core.security import create_access_token, hash_password
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.policy import Policy
from app.models.user import User
from app.schemas.policies import PolicyCondition


async def create_test_identity(db_session):
    user = User(
        full_name="Policy Registry Tester",
        email=f"policy-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )
    organization = Organization(
        name="AgentOS Policy Test Organization",
        slug=f"policy-test-{uuid.uuid4().hex[:10]}",
    )

    db_session.add_all([user, organization])
    await db_session.flush()

    membership = OrganizationMembership(
        organization_id=organization.id,
        user_id=user.id,
        role="owner",
        is_active=True,
    )
    db_session.add(membership)
    await db_session.flush()

    token = create_access_token(str(user.id))

    return user, organization, {
        "Authorization": f"Bearer {token}",
    }


async def create_member_identity(db_session, organization):
    user = User(
        full_name="Policy Member Tester",
        email=f"policy-member-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )

    db_session.add(user)
    await db_session.flush()

    membership = OrganizationMembership(
        organization_id=organization.id,
        user_id=user.id,
        role="developer",
        is_active=True,
    )

    db_session.add(membership)
    await db_session.flush()

    token = create_access_token(str(user.id))

    return user, {
        "Authorization": f"Bearer {token}",
    }


def policy_payload(**overrides):
    payload = {
        "name": "Sensitive Data Protection",
        "description": "Require approval for sensitive operations.",
        "effect": "require_approval",
        "tool_pattern": "email",
        "resource_pattern": "sensitive/*",
        "priority": 50,
        "conditions": [
            {
                "field": "data_classification",
                "operator": "eq",
                "value": "sensitive",
            }
        ],
    }
    payload.update(overrides)
    return payload


@pytest.mark.asyncio
async def test_create_policy_success(client, db_session):
    user, organization, headers = await create_test_identity(db_session)

    response = await client.post(
        f"/api/v1/organizations/{organization.id}/policies",
        headers=headers,
        json=policy_payload(),
    )

    assert response.status_code == 201

    data = response.json()
    assert data["organization_id"] == str(organization.id)
    assert data["created_by"] == str(user.id)
    assert data["name"] == "Sensitive Data Protection"
    assert data["effect"] == "require_approval"
    assert data["priority"] == 50
    assert data["is_active"] is True
    assert data["conditions"][0]["operator"] == "eq"


@pytest.mark.asyncio
async def test_list_and_filter_policies(client, db_session):
    user, organization, headers = await create_test_identity(db_session)

    first = Policy(
        organization_id=organization.id,
        created_by=user.id,
        name="Active Policy",
        effect="deny",
        is_active=True,
    )
    second = Policy(
        organization_id=organization.id,
        created_by=user.id,
        name="Inactive Policy",
        effect="require_approval",
        is_active=False,
    )

    db_session.add_all([first, second])
    await db_session.flush()

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/policies",
        headers=headers,
    )

    assert response.status_code == 200
    assert len(response.json()) == 2

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/policies",
        headers=headers,
        params={"active_only": "true"},
    )

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["name"] == "Active Policy"


@pytest.mark.asyncio
async def test_get_policy_details(client, db_session):
    user, organization, headers = await create_test_identity(db_session)

    policy = Policy(
        organization_id=organization.id,
        created_by=user.id,
        name="Read Policy",
        effect="deny",
    )
    db_session.add(policy)
    await db_session.flush()

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/policies/{policy.id}",
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["id"] == str(policy.id)
    assert response.json()["name"] == "Read Policy"


@pytest.mark.asyncio
async def test_update_policy_success(client, db_session):
    user, organization, headers = await create_test_identity(db_session)

    policy = Policy(
        organization_id=organization.id,
        created_by=user.id,
        name="Original Policy",
        effect="deny",
        priority=100,
    )
    db_session.add(policy)
    await db_session.flush()

    response = await client.patch(
        f"/api/v1/organizations/{organization.id}/policies/{policy.id}",
        headers=headers,
        json={
            "name": "Updated Policy",
            "priority": 10,
            "is_active": False,
        },
    )

    assert response.status_code == 200
    assert response.json()["name"] == "Updated Policy"
    assert response.json()["priority"] == 10
    assert response.json()["is_active"] is False


@pytest.mark.asyncio
async def test_policy_effect_allow_is_rejected(client, db_session):
    _, organization, headers = await create_test_identity(db_session)

    response = await client.post(
        f"/api/v1/organizations/{organization.id}/policies",
        headers=headers,
        json=policy_payload(effect="allow"),
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_invalid_condition_operator_is_rejected(client, db_session):
    _, organization, headers = await create_test_identity(db_session)

    response = await client.post(
        f"/api/v1/organizations/{organization.id}/policies",
        headers=headers,
        json=policy_payload(
            conditions=[
                {
                    "field": "classification",
                    "operator": "contains",
                    "value": "sensitive",
                }
            ]
        ),
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_member_cannot_create_or_update_policy(client, db_session):
    owner, organization, _owner_headers = await create_test_identity(
        db_session
    )

    policy = Policy(
        organization_id=organization.id,
        created_by=owner.id,
        name="Owner Policy",
        effect="deny",
    )
    db_session.add(policy)
    await db_session.flush()

    _, member_headers = await create_member_identity(
        db_session,
        organization,
    )

    create_response = await client.post(
        f"/api/v1/organizations/{organization.id}/policies",
        headers=member_headers,
        json=policy_payload(),
    )

    assert create_response.status_code == 403

    update_response = await client.patch(
        f"/api/v1/organizations/{organization.id}/policies/{policy.id}",
        headers=member_headers,
        json={"name": "Member Modified Policy"},
    )

    assert update_response.status_code == 403


@pytest.mark.asyncio
async def test_other_organization_policy_is_not_accessible(
    client,
    db_session,
):
    user, organization, headers = await create_test_identity(db_session)

    other_organization = Organization(
        name="Other Policy Organization",
        slug=f"other-policy-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(other_organization)
    await db_session.flush()

    policy = Policy(
        organization_id=other_organization.id,
        created_by=user.id,
        name="External Policy",
        effect="deny",
    )
    db_session.add(policy)
    await db_session.flush()

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/policies/{policy.id}",
        headers=headers,
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_duplicate_policy_name_returns_conflict(client, db_session):
    user, organization, headers = await create_test_identity(db_session)

    existing = Policy(
        organization_id=organization.id,
        created_by=user.id,
        name="Duplicate Policy",
        effect="deny",
    )
    db_session.add(existing)
    await db_session.flush()

    response = await client.post(
        f"/api/v1/organizations/{organization.id}/policies",
        headers=headers,
        json=policy_payload(name="Duplicate Policy"),
    )

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_missing_authentication_returns_401(client, db_session):
    _, organization, _ = await create_test_identity(db_session)

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/policies",
    )

    assert response.status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        {"name": "  "},
        {"tool_pattern": "  "},
        {"resource_pattern": "  "},
        {
            "conditions": [
                {
                    "field": "  ",
                    "operator": "eq",
                    "value": "sensitive",
                }
            ]
        },
    ],
)
async def test_create_policy_rejects_whitespace_values(
    client,
    db_session,
    overrides,
):
    _, organization, headers = await create_test_identity(db_session)

    response = await client.post(
        f"/api/v1/organizations/{organization.id}/policies",
        headers=headers,
        json=policy_payload(**overrides),
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_update_policy_rejects_whitespace_name(client, db_session):
    user, organization, headers = await create_test_identity(db_session)

    policy = Policy(
        organization_id=organization.id,
        created_by=user.id,
        name="Original Policy",
        effect="deny",
    )
    db_session.add(policy)
    await db_session.flush()

    response = await client.patch(
        f"/api/v1/organizations/{organization.id}/policies/{policy.id}",
        headers=headers,
        json={"name": "  "},
    )

    assert response.status_code == 422

    await db_session.refresh(policy)
    assert policy.name == "Original Policy"


@pytest.mark.parametrize(
    "invalid_value",
    [
        float("nan"),
        float("inf"),
        float("-inf"),
    ],
    ids=["nan", "positive-infinity", "negative-infinity"],
)
def test_policy_condition_rejects_non_finite_gt_values(invalid_value):
    with pytest.raises(ValidationError):
        PolicyCondition(
            field="amount",
            operator="gt",
            value=invalid_value,
        )
