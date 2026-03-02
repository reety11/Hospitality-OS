"""Tests for GET /v1/dashboard/overview endpoint."""
from datetime import date
from unittest.mock import MagicMock, patch

import jwt
import pytest
from fastapi.testclient import TestClient

from hospo_dash_api.app import create_app


def create_test_token(
    user_id: str = "00000000-0000-0000-0000-000000000001",
    tenant_id: str = "00000000-0000-0000-0000-000000000002",
    secret: str = "secret",
) -> str:
    """Create a valid JWT token for testing."""
    raw_token = jwt.encode(
        {"user_id": user_id, "tenant_id": tenant_id},
        secret,
        algorithm="HS256",
    )
    return raw_token if isinstance(raw_token, str) else raw_token.decode("utf-8")


@pytest.fixture
def client() -> TestClient:
    """Create a test client."""
    return TestClient(create_app())


@pytest.fixture
def auth_headers() -> dict[str, str]:
    """Create authorization headers with a valid token."""
    token = create_test_token()
    return {"Authorization": f"Bearer {token}"}


class TestDashboardOverviewEndpoint:
    """Tests for the dashboard overview endpoint."""

    def test_endpoint_requires_auth(self, client: TestClient) -> None:
        """Test that the endpoint requires authentication."""
        response = client.get("/v1/dashboard/overview")
        assert response.status_code == 401

    def test_endpoint_rejects_invalid_token(self, client: TestClient) -> None:
        """Test that the endpoint rejects invalid tokens."""
        response = client.get(
            "/v1/dashboard/overview",
            headers={"Authorization": "Bearer invalid-token"},
        )
        assert response.status_code == 401

    @patch("hospo_dash_api.app.get_bigquery_client")
    @patch("hospo_dash_api.app.get_marts_dataset")
    def test_endpoint_returns_data_for_date(
        self,
        mock_get_dataset: MagicMock,
        mock_get_client: MagicMock,
        client: TestClient,
        auth_headers: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Test that the endpoint returns dashboard data for a specific date."""
        monkeypatch.setenv("DEV_JWT_SECRET", "secret")
        mock_get_dataset.return_value = "hospo_marts"
        
        # Create a mock row that simulates BigQuery result
        mock_row = MagicMock()
        mock_row.business_date = date(2024, 1, 15)
        mock_row.net_sales = 1234.56
        mock_row.gross_sales = 1500.00
        mock_row.total_checks = 42
        mock_row.avg_check_value = 29.39
        mock_row.booked_covers = 100
        
        # Create a mock query result that can be iterated
        mock_result = MagicMock()
        mock_result.__iter__ = MagicMock(return_value=iter([mock_row]))
        
        # Create a mock query job
        mock_query_job = MagicMock()
        mock_query_job.result.return_value = mock_result
        
        # Create mock BigQuery client
        mock_bq_client = MagicMock()
        mock_bq_client.query.return_value = mock_query_job
        mock_get_client.return_value = mock_bq_client
        
        response = client.get(
            "/v1/dashboard/overview?business_date=2024-01-15",
            headers=auth_headers,
        )
        
        assert response.status_code == 200
        data = response.json()
        assert data["business_date"] == "2024-01-15"
        assert data["net_sales"] == 1234.56
        assert data["gross_sales"] == 1500.00
        assert data["total_checks"] == 42
        assert data["avg_check_value"] == 29.39
        assert data["booked_covers"] == 100

    @patch("hospo_dash_api.app.get_bigquery_client")
    @patch("hospo_dash_api.app.get_marts_dataset")
    def test_endpoint_returns_404_when_no_data(
        self,
        mock_get_dataset: MagicMock,
        mock_get_client: MagicMock,
        client: TestClient,
        auth_headers: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Test that the endpoint returns 404 when no data is found."""
        monkeypatch.setenv("DEV_JWT_SECRET", "secret")
        mock_get_dataset.return_value = "hospo_marts"
        
        # Create a mock query result that returns no rows
        mock_result = MagicMock()
        mock_result.__iter__ = MagicMock(return_value=iter([]))
        
        mock_query_job = MagicMock()
        mock_query_job.result.return_value = mock_result
        
        mock_bq_client = MagicMock()
        mock_bq_client.query.return_value = mock_query_job
        mock_get_client.return_value = mock_bq_client
        
        response = client.get(
            "/v1/dashboard/overview?business_date=2024-01-15",
            headers=auth_headers,
        )
        
        assert response.status_code == 404
        assert "No dashboard data found" in response.json()["detail"]

    @patch("hospo_dash_api.app.get_bigquery_client")
    @patch("hospo_dash_api.app.get_marts_dataset")
    def test_endpoint_includes_business_date_filter_in_sql(
        self,
        mock_get_dataset: MagicMock,
        mock_get_client: MagicMock,
        client: TestClient,
        auth_headers: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Test that the SQL query includes business_date filter."""
        monkeypatch.setenv("DEV_JWT_SECRET", "secret")
        mock_get_dataset.return_value = "hospo_marts"
        
        # Create a mock row
        mock_row = MagicMock()
        mock_row.business_date = date(2024, 1, 15)
        mock_row.net_sales = 100.0
        mock_row.gross_sales = 100.0
        mock_row.total_checks = 1
        mock_row.avg_check_value = 100.0
        mock_row.booked_covers = 1
        
        mock_result = MagicMock()
        mock_result.__iter__ = MagicMock(return_value=iter([mock_row]))
        
        mock_query_job = MagicMock()
        mock_query_job.result.return_value = mock_result
        
        mock_bq_client = MagicMock()
        mock_bq_client.query.return_value = mock_query_job
        mock_get_client.return_value = mock_bq_client
        
        response = client.get(
            "/v1/dashboard/overview?business_date=2024-01-15",
            headers=auth_headers,
        )
        
        assert response.status_code == 200
        
        # Verify the query was called and contains business_date filter
        call_args = mock_bq_client.query.call_args
        query_string = call_args[0][0]
        job_config = call_args[1]["job_config"]
        
        # Check that query contains the business_date filter
        assert "business_date = @business_date" in query_string
        assert "agg_daily_site_kpis" in query_string
        
        # Check query parameters include business_date
        params = job_config.query_parameters
        params_dict = {p.name: p.value for p in params}
        assert "business_date" in params_dict
        assert params_dict["business_date"] == "2024-01-15"

    @patch("hospo_dash_api.app.get_bigquery_client")
    @patch("hospo_dash_api.app.get_marts_dataset")
    def test_endpoint_includes_tenant_id_parameter(
        self,
        mock_get_dataset: MagicMock,
        mock_get_client: MagicMock,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Test that the SQL query includes tenant_id parameter."""
        monkeypatch.setenv("DEV_JWT_SECRET", "secret")
        mock_get_dataset.return_value = "hospo_marts"
        
        # Create a mock row
        mock_row = MagicMock()
        mock_row.business_date = date(2024, 1, 15)
        mock_row.net_sales = 100.0
        mock_row.gross_sales = 100.0
        mock_row.total_checks = 1
        mock_row.avg_check_value = 100.0
        mock_row.booked_covers = 1
        
        mock_result = MagicMock()
        mock_result.__iter__ = MagicMock(return_value=iter([mock_row]))
        
        mock_query_job = MagicMock()
        mock_query_job.result.return_value = mock_result
        
        mock_bq_client = MagicMock()
        mock_bq_client.query.return_value = mock_query_job
        mock_get_client.return_value = mock_bq_client
        
        tenant_id = "00000000-0000-0000-0000-000000000002"
        token = create_test_token(tenant_id=tenant_id)
        auth_headers = {"Authorization": f"Bearer {token}"}
        
        response = client.get(
            "/v1/dashboard/overview?business_date=2024-01-15",
            headers=auth_headers,
        )
        
        assert response.status_code == 200
        
        # Verify tenant_id was used in the query
        call_args = mock_bq_client.query.call_args
        query_string = call_args[0][0]
        job_config = call_args[1]["job_config"]
        
        # Check that query contains tenant_id filter
        assert "tenant_id = @tenant_id" in query_string
        
        # Check query parameters include tenant_id
        params = job_config.query_parameters
        params_dict = {p.name: p.value for p in params}
        assert "tenant_id" in params_dict
        assert params_dict["tenant_id"] == tenant_id
