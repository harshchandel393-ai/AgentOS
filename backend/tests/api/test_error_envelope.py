import pytest


@pytest.mark.asyncio
async def test_not_found_returns_error_envelope(client):
    response = await client.get("/api/v1/definitely-not-a-route")

    assert response.status_code == 404
    body = response.json()
    assert "detail" not in body
    error = body["error"]
    assert error["code"] == "not_found"
    assert isinstance(error["message"], str) and error["message"]
    assert isinstance(error["request_id"], str) and error["request_id"]
    assert response.headers["x-request-id"] == error["request_id"]


@pytest.mark.asyncio
async def test_unauthorized_envelope_preserves_www_authenticate(client):
    response = await client.get("/api/v1/auth/me")

    assert response.status_code == 401
    body = response.json()
    assert body["error"]["code"] == "unauthorized"
    assert body["error"]["message"] == (
        "Invalid or missing authentication token."
    )
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.asyncio
async def test_validation_error_envelope_includes_details(client):
    response = await client.post("/api/v1/auth/login", json={})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert isinstance(error["details"], list) and error["details"]
    first = error["details"][0]
    assert set(first) == {"loc", "msg", "type"}


@pytest.mark.asyncio
async def test_inbound_request_id_is_echoed(client):
    correlation = "test-correlation-abc123"
    response = await client.get(
        "/api/v1/definitely-not-a-route",
        headers={"X-Request-ID": correlation},
    )

    assert response.status_code == 404
    assert response.headers["x-request-id"] == correlation
    assert response.json()["error"]["request_id"] == correlation
