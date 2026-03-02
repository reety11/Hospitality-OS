from unittest.mock import MagicMock

import pytest

from hospo_dash_api.bigquery import (
    BigQueryConfigError,
    get_bigquery_client,
    get_marts_dataset,
    get_tenant_scoped_query,
)


def test_get_bigquery_client_requires_project(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GCP_PROJECT", raising=False)

    with pytest.raises(BigQueryConfigError, match="GCP_PROJECT"):
        get_bigquery_client()


def test_get_bigquery_client_constructs_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GCP_PROJECT", "test-project")

    called: dict[str, object] = {}

    def fake_client(*, project: str) -> MagicMock:
        called["project"] = project
        return MagicMock(name="BigQueryClient")

    monkeypatch.setattr("hospo_dash_api.bigquery.bigquery.Client", fake_client)

    client = get_bigquery_client()

    assert called == {"project": "test-project"}
    assert isinstance(client, MagicMock)


def test_get_marts_dataset_reads_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BQ_DATASET_MARTS", "marts")
    assert get_marts_dataset() == "marts"


def test_get_marts_dataset_requires_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BQ_DATASET_MARTS", raising=False)
    with pytest.raises(BigQueryConfigError, match="BQ_DATASET_MARTS"):
        get_marts_dataset()


class TestGetTenantScopedQuery:
    """Tests for tenant-scoped query helper."""

    def test_rejects_missing_tenant_id(self) -> None:
        with pytest.raises(ValueError, match="tenant_id is required"):
            get_tenant_scoped_query("", "SELECT * FROM table")

    def test_rejects_empty_tenant_id(self) -> None:
        with pytest.raises(ValueError, match="tenant_id is required"):
            get_tenant_scoped_query("   ", "SELECT * FROM table")

    def test_rejects_none_tenant_id(self) -> None:
        with pytest.raises(ValueError, match="tenant_id is required"):
            get_tenant_scoped_query(None, "SELECT * FROM table")  # type: ignore[arg-type]

    def test_returns_query_with_tenant_id_param(self) -> None:
        tenant_id = "123e4567-e89b-12d3-a456-426614174000"
        query = "SELECT * FROM orders WHERE tenant_id = @tenant_id"

        result_query, params = get_tenant_scoped_query(tenant_id, query)

        assert result_query == query
        assert params["tenant_id"] == tenant_id

    def test_preserves_existing_params(self) -> None:
        tenant_id = "123e4567-e89b-12d3-a456-426614174000"
        query = "SELECT * FROM orders WHERE tenant_id = @tenant_id AND date = @date"
        existing_params = {"date": "2024-01-01"}

        result_query, params = get_tenant_scoped_query(tenant_id, query, existing_params)

        assert result_query == query
        assert params["tenant_id"] == tenant_id
        assert params["date"] == "2024-01-01"

    def test_handles_uuid_format_tenant_id(self) -> None:
        tenant_id = "a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11"
        query = "SELECT * FROM metrics WHERE tenant_id = @tenant_id"

        result_query, params = get_tenant_scoped_query(tenant_id, query)

        assert params["tenant_id"] == tenant_id
