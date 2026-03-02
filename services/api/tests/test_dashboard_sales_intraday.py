"""Tests for GET /v1/dashboard/sales/intraday endpoint."""
from datetime import date, time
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


class TestDashboardSalesIntradayEndpoint:
    """Tests for the dashboard sales intraday endpoint."""

    def test_endpoint_requires_auth(self, client: TestClient) -> None:
        """Test that the endpoint requires authentication."""
        response = client.get("/v1/dashboard/sales/intraday?site_id=test-site")
        assert response.status_code == 401

    def test_endpoint_rejects_invalid_token(self, client: TestClient) -> None:
        """Test that the endpoint rejects invalid tokens."""
        response = client.get(
            "/v1/dashboard/sales/intraday?site_id=test-site",
            headers={"Authorization": "Bearer invalid-token"},
        )
        assert response.status_code == 401

    def test_endpoint_requires_site_id(
        self,
        client: TestClient,
        auth_headers: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Test that the endpoint requires site_id parameter."""
        monkeypatch.setenv("DEV_JWT_SECRET", "secret")
        response = client.get(
            "/v1/dashboard/sales/intraday",
            headers=auth_headers,
        )
        # site_id is required (missing → 422 validation error)
        assert response.status_code == 422

    @patch("hospo_dash_api.app.get_bigquery_client")
    @patch("hospo_dash_api.app.get_marts_dataset")
    def test_endpoint_returns_buckets_for_site_and_date(
        self,
        mock_get_dataset: MagicMock,
        mock_get_client: MagicMock,
        client: TestClient,
        auth_headers: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Test that the endpoint returns intraday buckets for a specific site and date."""
        monkeypatch.setenv("DEV_JWT_SECRET", "secret")
        mock_get_dataset.return_value = "hospo_marts"
        
        # Create mock rows for different time buckets
        mock_rows = []
        for hour in range(9, 15):  # 9:00 to 14:00
            for minute in (0, 15, 30, 45):
                mock_row = MagicMock()
                mock_row.site_id = "test-site-001"
                mock_row.business_date = date(2024, 1, 15)
                mock_row.time_bucket = time(hour, minute)
                mock_row.net_sales = float(hour * 100 + minute)
                mock_row.cumulative_net_sales = float(hour * 400 + minute * 2)
                mock_rows.append(mock_row)
        
        # Create a mock query result
        mock_result = MagicMock()
        mock_result.__iter__ = MagicMock(return_value=iter(mock_rows))
        
        mock_query_job = MagicMock()
        mock_query_job.result.return_value = mock_result
        
        mock_bq_client = MagicMock()
        mock_bq_client.query.return_value = mock_query_job
        mock_get_client.return_value = mock_bq_client
        
        response = client.get(
            "/v1/dashboard/sales/intraday?site_id=test-site-001&business_date=2024-01-15",
            headers=auth_headers,
        )
        
        assert response.status_code == 200
        data = response.json()
        assert data["site_id"] == "test-site-001"
        assert data["business_date"] == "2024-01-15"
        assert len(data["buckets"]) == 24  # 6 hours * 4 buckets per hour
        
        # Check first bucket
        first_bucket = data["buckets"][0]
        assert first_bucket["time_bucket"] == "09:00"
        assert "net_sales" in first_bucket
        assert "cumulative_net_sales" in first_bucket

    @patch("hospo_dash_api.app.get_bigquery_client")
    @patch("hospo_dash_api.app.get_marts_dataset")
    def test_endpoint_returns_empty_buckets_when_no_data(
        self,
        mock_get_dataset: MagicMock,
        mock_get_client: MagicMock,
        client: TestClient,
        auth_headers: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Test that the endpoint returns empty buckets list when no data is found."""
        monkeypatch.setenv("DEV_JWT_SECRET", "secret")
        mock_get_dataset.return_value = "hospo_marts"
        
        # Create a mock query result with no rows
        mock_result = MagicMock()
        mock_result.__iter__ = MagicMock(return_value=iter([]))
        
        mock_query_job = MagicMock()
        mock_query_job.result.return_value = mock_result
        
        mock_bq_client = MagicMock()
        mock_bq_client.query.return_value = mock_query_job
        mock_get_client.return_value = mock_bq_client
        
        response = client.get(
            "/v1/dashboard/sales/intraday?site_id=test-site-001&business_date=2024-01-15",
            headers=auth_headers,
        )
        
        assert response.status_code == 200
        data = response.json()
        assert data["site_id"] == "test-site-001"
        assert data["business_date"] == "2024-01-15"
        assert data["buckets"] == []

    @patch("hospo_dash_api.app.get_bigquery_client")
    @patch("hospo_dash_api.app.get_marts_dataset")
    def test_endpoint_includes_site_id_filter_in_sql(
        self,
        mock_get_dataset: MagicMock,
        mock_get_client: MagicMock,
        client: TestClient,
        auth_headers: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Test that the SQL query includes site_id filter."""
        monkeypatch.setenv("DEV_JWT_SECRET", "secret")
        mock_get_dataset.return_value = "hospo_marts"
        
        # Create a mock row
        mock_row = MagicMock()
        mock_row.site_id = "test-site-001"
        mock_row.business_date = date(2024, 1, 15)
        mock_row.time_bucket = time(12, 0)
        mock_row.net_sales = 500.0
        mock_row.cumulative_net_sales = 2000.0
        
        mock_result = MagicMock()
        mock_result.__iter__ = MagicMock(return_value=iter([mock_row]))
        
        mock_query_job = MagicMock()
        mock_query_job.result.return_value = mock_result
        
        mock_bq_client = MagicMock()
        mock_bq_client.query.return_value = mock_query_job
        mock_get_client.return_value = mock_bq_client
        
        site_id = "test-site-001"
        response = client.get(
            f"/v1/dashboard/sales/intraday?site_id={site_id}&business_date=2024-01-15",
            headers=auth_headers,
        )
        
        assert response.status_code == 200
        
        # Verify the query was called and contains site_id filter
        call_args = mock_bq_client.query.call_args
        query_string = call_args[0][0]
        job_config = call_args[1]["job_config"]
        
        # Check that query contains the site_id filter
        assert "site_id = @site_id" in query_string
        assert "agg_intraday_sales_15m" in query_string
        
        # Check query parameters include site_id
        params = job_config.query_parameters
        params_dict = {p.name: p.value for p in params}
        assert "site_id" in params_dict
        assert params_dict["site_id"] == site_id

    @patch("hospo_dash_api.app.get_bigquery_client")
    @patch("hospo_dash_api.app.get_marts_dataset")
    def test_endpoint_includes_date_filter_in_sql(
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
        mock_row.site_id = "test-site-001"
        mock_row.business_date = date(2024, 1, 15)
        mock_row.time_bucket = time(12, 0)
        mock_row.net_sales = 500.0
        mock_row.cumulative_net_sales = 2000.0
        
        mock_result = MagicMock()
        mock_result.__iter__ = MagicMock(return_value=iter([mock_row]))
        
        mock_query_job = MagicMock()
        mock_query_job.result.return_value = mock_result
        
        mock_bq_client = MagicMock()
        mock_bq_client.query.return_value = mock_query_job
        mock_get_client.return_value = mock_bq_client
        
        response = client.get(
            "/v1/dashboard/sales/intraday?site_id=test-site-001&business_date=2024-01-15",
            headers=auth_headers,
        )
        
        assert response.status_code == 200
        
        # Verify the query was called and contains business_date filter
        call_args = mock_bq_client.query.call_args
        query_string = call_args[0][0]
        job_config = call_args[1]["job_config"]
        
        # Check that query contains the business_date filter
        assert "business_date = @business_date" in query_string
        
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
        mock_row.site_id = "test-site-001"
        mock_row.business_date = date(2024, 1, 15)
        mock_row.time_bucket = time(12, 0)
        mock_row.net_sales = 500.0
        mock_row.cumulative_net_sales = 2000.0
        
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
            "/v1/dashboard/sales/intraday?site_id=test-site-001&business_date=2024-01-15",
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

    @patch("hospo_dash_api.app.get_bigquery_client")
    @patch("hospo_dash_api.app.get_marts_dataset")
    def test_endpoint_defaults_to_today_when_date_missing(
        self,
        mock_get_dataset: MagicMock,
        mock_get_client: MagicMock,
        client: TestClient,
        auth_headers: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Test that the endpoint defaults to today when business_date is not provided."""
        monkeypatch.setenv("DEV_JWT_SECRET", "secret")
        monkeypatch.setenv("TZ", "UTC")
        mock_get_dataset.return_value = "hospo_marts"
        
        # Create a mock row
        mock_row = MagicMock()
        mock_row.site_id = "test-site-001"
        mock_row.business_date = date.today()
        mock_row.time_bucket = time(12, 0)
        mock_row.net_sales = 500.0
        mock_row.cumulative_net_sales = 2000.0
        
        mock_result = MagicMock()
        mock_result.__iter__ = MagicMock(return_value=iter([mock_row]))
        
        mock_query_job = MagicMock()
        mock_query_job.result.return_value = mock_result
        
        mock_bq_client = MagicMock()
        mock_bq_client.query.return_value = mock_query_job
        mock_get_client.return_value = mock_bq_client
        
        response = client.get(
            "/v1/dashboard/sales/intraday?site_id=test-site-001",
            headers=auth_headers,
        )
        
        assert response.status_code == 200
        
        # Verify the query was called with today's date
        call_args = mock_bq_client.query.call_args
        job_config = call_args[1]["job_config"]
        params = job_config.query_parameters
        params_dict = {p.name: p.value for p in params}
        
        assert params_dict["business_date"] == date.today().isoformat()
