import jwt
import pytest
from fastapi.testclient import TestClient

from hospo_dash_api.app import create_app


def test_health_is_public() -> None:
    client = TestClient(create_app())
    resp = client.get("/health")
    assert resp.status_code == 200


def test_v1_requires_bearer_token() -> None:
    client = TestClient(create_app())
    resp = client.get("/v1/ping")
    assert resp.status_code == 401


def test_v1_rejects_invalid_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEV_JWT_SECRET", "secret")
    client = TestClient(create_app())

    resp = client.get("/v1/ping", headers={"Authorization": "Bearer not-a-jwt"})
    assert resp.status_code == 401


def test_v1_allows_valid_dev_jwt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEV_JWT_SECRET", "secret")
    raw_token = jwt.encode(
        {
            "user_id": "00000000-0000-0000-0000-000000000001",
            "tenant_id": "00000000-0000-0000-0000-000000000002",
        },
        "secret",
        algorithm="HS256",
    )
    token = raw_token.decode("utf-8") if isinstance(raw_token, bytes) else raw_token

    client = TestClient(create_app())
    resp = client.get("/v1/ping", headers={"Authorization": f"Bearer {token}"})

    assert resp.status_code == 200
    assert resp.json() == {
        "status": "ok",
        "user_id": "00000000-0000-0000-0000-000000000001",
        "tenant_id": "00000000-0000-0000-0000-000000000002",
    }
