import os
import uuid
from datetime import UTC, datetime

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from hospo_dash_api.app import create_app
from hospo_dash_api.models import Site, Tenant, User


def _mint_token(*, secret: str, user_id: uuid.UUID, tenant_id: uuid.UUID) -> str:
    raw_token = jwt.encode(
        {"user_id": str(user_id), "tenant_id": str(tenant_id)},
        secret,
        algorithm="HS256",
    )
    return raw_token.decode("utf-8") if isinstance(raw_token, bytes) else raw_token


@pytest.mark.skipif(
    os.getenv("DATABASE_URL") is None,
    reason="DATABASE_URL is not set (set it to run DB-backed API tests)",
)
def test_v1_sites_is_tenant_scoped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEV_JWT_SECRET", "secret")
    engine = create_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)

    tenant_1_id = uuid.uuid4()
    tenant_2_id = uuid.uuid4()
    user_id = uuid.uuid4()
    site_1_id = uuid.uuid4()
    site_2_id = uuid.uuid4()

    now = datetime.now(UTC)

    with Session(engine) as session:
        session.add_all(
            [
                Tenant(id=tenant_1_id, name="Tenant 1", created_at=now, updated_at=now),
                Tenant(id=tenant_2_id, name="Tenant 2", created_at=now, updated_at=now),
                User(
                    id=user_id,
                    tenant_id=tenant_1_id,
                    email="u@example.com",
                    created_at=now,
                    updated_at=now,
                ),
                Site(
                    id=site_1_id,
                    tenant_id=tenant_1_id,
                    name="Site 1",
                    created_at=now,
                    updated_at=now,
                ),
                Site(
                    id=site_2_id,
                    tenant_id=tenant_2_id,
                    name="Site 2",
                    created_at=now,
                    updated_at=now,
                ),
            ]
        )
        session.commit()

    client = TestClient(create_app())
    token = _mint_token(secret="secret", user_id=user_id, tenant_id=tenant_1_id)
    resp = client.get("/v1/sites", headers={"Authorization": f"Bearer {token}"})

    assert resp.status_code == 200
    assert resp.json() == [{"id": str(site_1_id), "name": "Site 1"}]


def test_v1_me_echoes_token_when_user_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEV_JWT_SECRET", "secret")
    client = TestClient(create_app())

    user_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    token = _mint_token(secret="secret", user_id=user_id, tenant_id=tenant_id)
    resp = client.get("/v1/me", headers={"Authorization": f"Bearer {token}"})

    assert resp.status_code == 200
    assert resp.json() == {"user_id": str(user_id), "tenant_id": str(tenant_id)}
