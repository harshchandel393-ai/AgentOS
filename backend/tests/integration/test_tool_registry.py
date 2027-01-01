import uuid

import pytest

from app.core.security import create_access_token, hash_password
from app.models.organization import Organization
from app.models.organization_membership import OrganizationMembership
from app.models.tool import Tool
from app.models.user import User


async def create_test_identity(db_session, role="owner"):
    user = User(
        full_name="Tool Registry Tester",
        email=f"tool-{uuid.uuid4().hex[:10]}@example.com",
        hashed_password=hash_password("Test-Password-2026!"),
    )
    organization = Organization(
        name="AgentOS Tool Test Organization",
        slug=f"tool-test-{uuid.uuid4().hex[:10]}",
    )

    db_session.add_all([user, organization])
    await db_session.flush()

    membership = OrganizationMembership(
        organization_id=organization.id,
        user_id=user.id,
        role=role,
        is_active=True,
    )
    db_session.add(membership)
    await db_session.flush()

    token = create_access_token(str(user.id))

    return user, organization, {
        "Authorization": f"Bearer {token}",
    }


@pytest.mark.asyncio
async def test_create_tool_success(client, db_session):
    user, organization, headers = await create_test_identity(db_session)

    response = await client.post(
        f"/api/v1/organizations/{organization.id}/tools",
        headers=headers,
        json={
            "name": "Web Search",
            "description": "Performs controlled web searches.",
            "tool_type": "web_search",
            "configuration": {"max_results": 10},
        },
    )

    assert response.status_code == 201
    assert response.json()["name"] == "Web Search"
    assert response.json()["tool_type"] == "web_search"
    assert response.json()["configuration"] == {"max_results": 10}
    assert response.json()["organization_id"] == str(organization.id)
    assert response.json()["created_by"] == str(user.id)


@pytest.mark.asyncio
async def test_list_tools_returns_organization_tools(client, db_session):
    user, organization, headers = await create_test_identity(db_session)

    db_session.add(
        Tool(
            organization_id=organization.id,
            created_by=user.id,
            name="Database Reader",
            tool_type="database",
            configuration={"read_only": True},
        )
    )
    await db_session.flush()

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/tools",
        headers=headers,
    )

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["name"] == "Database Reader"


@pytest.mark.asyncio
async def test_get_tool_details_success(client, db_session):
    user, organization, headers = await create_test_identity(db_session)

    tool = Tool(
        organization_id=organization.id,
        created_by=user.id,
        name="Email Sender",
        tool_type="email",
        configuration={"approval_required": True},
    )
    db_session.add(tool)
    await db_session.flush()

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/tools/{tool.id}",
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["id"] == str(tool.id)
    assert response.json()["configuration"]["approval_required"] is True


@pytest.mark.asyncio
async def test_update_tool_success(client, db_session):
    user, organization, headers = await create_test_identity(db_session)

    tool = Tool(
        organization_id=organization.id,
        created_by=user.id,
        name="Old Tool Name",
        tool_type="custom",
    )
    db_session.add(tool)
    await db_session.flush()

    response = await client.patch(
        f"/api/v1/organizations/{organization.id}/tools/{tool.id}",
        headers=headers,
        json={
            "name": "Updated Tool Name",
            "status": "disabled",
            "configuration": {"safe_mode": True},
        },
    )

    assert response.status_code == 200
    assert response.json()["name"] == "Updated Tool Name"
    assert response.json()["status"] == "disabled"
    assert response.json()["configuration"]["safe_mode"] is True


@pytest.mark.asyncio
async def test_duplicate_tool_name_returns_409(client, db_session):
    _, organization, headers = await create_test_identity(db_session)

    payload = {
        "name": "Duplicate Tool",
        "tool_type": "custom",
    }
    url = f"/api/v1/organizations/{organization.id}/tools"

    first_response = await client.post(
        url,
        headers=headers,
        json=payload,
    )
    second_response = await client.post(
        url,
        headers=headers,
        json=payload,
    )

    assert first_response.status_code == 201
    assert second_response.status_code == 409


@pytest.mark.asyncio
async def test_other_organization_access_is_denied(client, db_session):
    _, _, headers = await create_test_identity(db_session)

    other_organization = Organization(
        name="Other Tool Organization",
        slug=f"other-tool-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(other_organization)
    await db_session.flush()

    response = await client.get(
        f"/api/v1/organizations/{other_organization.id}/tools",
        headers=headers,
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_missing_authentication_returns_401(client, db_session):
    _, organization, _ = await create_test_identity(db_session)

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/tools",
    )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_tool_from_another_organization_is_hidden(client, db_session):
    user, organization, headers = await create_test_identity(db_session)

    other_organization = Organization(
        name="Separate Tool Organization",
        slug=f"separate-tool-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(other_organization)
    await db_session.flush()

    tool = Tool(
        organization_id=other_organization.id,
        created_by=user.id,
        name="Private Tool",
        tool_type="custom",
    )
    db_session.add(tool)
    await db_session.flush()

    response = await client.get(
        f"/api/v1/organizations/{organization.id}/tools/{tool.id}",
        headers=headers,
    )

    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Blueprint §8.2 schema parity: adapter_key / action / risk / input_schema /
# enabled
# ---------------------------------------------------------------------------


def tools_url(organization_id):
    return f"/api/v1/organizations/{organization_id}/tools"


@pytest.mark.asyncio
async def test_create_tool_with_blueprint_schema_fields(client, db_session):
    _, organization, headers = await create_test_identity(db_session)

    response = await client.post(
        tools_url(organization.id),
        headers=headers,
        json={
            "name": "Typed Search",
            "description": "A schema-validated web search tool.",
            "adapter_key": "web_search",
            "action": "execute",
            "risk": "high",
            "input_schema": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
                "additionalProperties": False,
            },
            "enabled": True,
            "configuration": {"max_results": 5},
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["adapter_key"] == "web_search"
    assert body["tool_type"] == "web_search"
    assert body["action"] == "execute"
    assert body["risk"] == "high"
    assert body["input_schema"]["required"] == ["query"]
    assert body["enabled"] is True
    assert body["status"] == "active"


@pytest.mark.asyncio
async def test_legacy_tool_type_is_accepted_as_adapter_key(client, db_session):
    _, organization, headers = await create_test_identity(db_session)

    response = await client.post(
        tools_url(organization.id),
        headers=headers,
        json={"name": "Legacy Client Tool", "tool_type": "calculator"},
    )

    assert response.status_code == 201
    assert response.json()["adapter_key"] == "calculator"
    assert response.json()["action"] == "execute"
    assert response.json()["risk"] == "medium"
    assert response.json()["enabled"] is True


@pytest.mark.asyncio
async def test_create_tool_missing_adapter_key_is_rejected(client, db_session):
    _, organization, headers = await create_test_identity(db_session)

    response = await client.post(
        tools_url(organization.id),
        headers=headers,
        json={"name": "No Adapter Tool"},
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_create_tool_with_unknown_adapter_is_rejected(client, db_session):
    _, organization, headers = await create_test_identity(db_session)

    response = await client.post(
        tools_url(organization.id),
        headers=headers,
        json={"name": "Unknown Adapter Tool", "adapter_key": "does-not-exist"},
    )

    assert response.status_code == 422
    assert "adapter" in response.json()["error"]["message"].lower()


@pytest.mark.asyncio
async def test_create_tool_with_unsupported_action_is_rejected(
    client, db_session
):
    _, organization, headers = await create_test_identity(db_session)

    response = await client.post(
        tools_url(organization.id),
        headers=headers,
        json={
            "name": "Bad Action Tool",
            "adapter_key": "web_search",
            "action": "delete",
        },
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_create_tool_with_invalid_risk_is_rejected(client, db_session):
    _, organization, headers = await create_test_identity(db_session)

    response = await client.post(
        tools_url(organization.id),
        headers=headers,
        json={
            "name": "Bad Risk Tool",
            "adapter_key": "web_search",
            "risk": "extreme",
        },
    )

    assert response.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "input_schema",
    [
        "not-an-object",
        {"$ref": "https://example.com/schema.json"},
        {"type": "string"},
        {"type": "object", "properties": {"x": {"type": "date"}}},
    ],
)
async def test_create_tool_with_invalid_input_schema_is_rejected(
    client, db_session, input_schema
):
    _, organization, headers = await create_test_identity(db_session)

    response = await client.post(
        tools_url(organization.id),
        headers=headers,
        json={
            "name": "Bad Schema Tool",
            "adapter_key": "web_search",
            "input_schema": input_schema,
        },
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_create_tool_with_unknown_field_is_rejected(client, db_session):
    _, organization, headers = await create_test_identity(db_session)

    response = await client.post(
        tools_url(organization.id),
        headers=headers,
        json={
            "name": "Extra Field Tool",
            "adapter_key": "web_search",
            "unexpected_field": True,
        },
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_create_disabled_tool_sets_status_disabled(client, db_session):
    _, organization, headers = await create_test_identity(db_session)

    response = await client.post(
        tools_url(organization.id),
        headers=headers,
        json={
            "name": "Disabled Tool",
            "adapter_key": "custom",
            "enabled": False,
        },
    )

    assert response.status_code == 201
    assert response.json()["enabled"] is False
    assert response.json()["status"] == "disabled"


@pytest.mark.asyncio
async def test_update_tool_enable_and_disable(client, db_session):
    user, organization, headers = await create_test_identity(db_session)

    tool = Tool(
        organization_id=organization.id,
        created_by=user.id,
        name="Toggle Tool",
        tool_type="custom",
    )
    db_session.add(tool)
    await db_session.flush()

    disable = await client.patch(
        f"{tools_url(organization.id)}/{tool.id}",
        headers=headers,
        json={"enabled": False},
    )
    assert disable.status_code == 200
    assert disable.json()["enabled"] is False
    assert disable.json()["status"] == "disabled"

    enable = await client.patch(
        f"{tools_url(organization.id)}/{tool.id}",
        headers=headers,
        json={"enabled": True},
    )
    assert enable.status_code == 200
    assert enable.json()["enabled"] is True
    assert enable.json()["status"] == "active"


@pytest.mark.asyncio
async def test_update_tool_with_disagreeing_enabled_and_status_is_rejected(
    client, db_session
):
    user, organization, headers = await create_test_identity(db_session)

    tool = Tool(
        organization_id=organization.id,
        created_by=user.id,
        name="Conflicting Toggle Tool",
        tool_type="custom",
    )
    db_session.add(tool)
    await db_session.flush()

    response = await client.patch(
        f"{tools_url(organization.id)}/{tool.id}",
        headers=headers,
        json={"enabled": True, "status": "disabled"},
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_update_tool_with_unknown_adapter_is_rejected(client, db_session):
    user, organization, headers = await create_test_identity(db_session)

    tool = Tool(
        organization_id=organization.id,
        created_by=user.id,
        name="Updatable Tool",
        tool_type="calculator",
    )
    db_session.add(tool)
    await db_session.flush()

    response = await client.patch(
        f"{tools_url(organization.id)}/{tool.id}",
        headers=headers,
        json={"adapter_key": "does-not-exist"},
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_viewer_role_cannot_mutate_the_registry(client, db_session):
    user, organization, headers = await create_test_identity(
        db_session, role="viewer"
    )

    create_response = await client.post(
        tools_url(organization.id),
        headers=headers,
        json={"name": "Viewer Tool", "adapter_key": "custom"},
    )
    assert create_response.status_code == 403

    tool = Tool(
        organization_id=organization.id,
        created_by=user.id,
        name="Viewer Existing Tool",
        tool_type="custom",
    )
    db_session.add(tool)
    await db_session.flush()

    patch_response = await client.patch(
        f"{tools_url(organization.id)}/{tool.id}",
        headers=headers,
        json={"enabled": False},
    )
    assert patch_response.status_code == 403


@pytest.mark.asyncio
async def test_create_tool_in_another_organization_is_denied(
    client, db_session
):
    _, _, headers = await create_test_identity(db_session)

    other_organization = Organization(
        name="Foreign Tool Organization",
        slug=f"foreign-tool-{uuid.uuid4().hex[:10]}",
    )
    db_session.add(other_organization)
    await db_session.flush()

    response = await client.post(
        tools_url(other_organization.id),
        headers=headers,
        json={"name": "Foreign Tool", "adapter_key": "custom"},
    )

    assert response.status_code == 404
