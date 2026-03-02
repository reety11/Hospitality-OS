import pytest
from fastapi.testclient import TestClient

from hospo_dash_api.app import create_app


def test_health_db_requires_database_url() -> None:
    client = TestClient(create_app())

    with pytest.raises(RuntimeError, match="DATABASE_URL is not set"):
        client.get("/health/db")


def test_health_db_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(create_app())

    monkeypatch.setenv("DATABASE_URL", "sqlite+pysqlite:///:memory:")
    resp = client.get("/health/db")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
