"""Tests for GET /v1/dashboard/reservations/pacing endpoint."""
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


class TestReservationsPacingEndpoint:
    """Tests for the reservations pacing endpoint."""

    def test_endpoint_requires_auth(self, client: TestClient) -> None:
        """Test that the endpoint requires authentication."""
        response = client.get("/v1/dashboard/reservations/pacing?site_id=site-123")
        assert response.status_code == 401

    def test_endpoint_rejects_invalid_token(self, client: TestClient) -> None:
        """Test that the endpoint rejects invalid tokens."""
        response = client.get(
            "/v1/dashboard/reservations/pacing?site_id=site-123",
            headers={"Authorization": "Bearer invalid-token"},
        )
        assert response.status_code == 401

    @patch("hospo_dash_api.app.get_bigquery_client")
    @patch("hospo_dash_api.app.get_marts_dataset")
    def test_endpoint_returns_buckets_structure(
        self,
        mock_get_dataset: MagicMock,
        mock_get_client: MagicMock,
        client: TestClient,
        auth_headers: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Test that the endpoint returns correct response structure."""
        monkeypatch.setenv("DEV_JWT_SECRET", "secret")
        mock_get_dataset.return_value = "hospo_marts"
        
        # Create mock rows simulating BigQuery result
        mock_row1 = MagicMock()
        mock_row1.time_bucket = None  # Will be handled by formatter
        mock_row1.booked_covers = 10
        mock_row1.cumulative_booked_covers = 10
        
        mock_row2 = MagicMock()
        mock_row2.time_bucket = None
        mock_row2.booked_covers = 5
        mock_row2.cumulative_booked_covers = 15
        
        mock_result = MagicMock()
        mock_result.__iter__ = MagicMock(return_value=iter([mock_row1, mock_row2]))
        
        mock_query_job = MagicMock()
        mock_query_job.result.return_value = mock_result
        
        mock_bq_client = MagicMock()
        mock_bq_client.query.return_value = mock_query_job
        mock_get_client.return_value = mock_bq_client
        
        response = client.get(
            "/v1/dashboard/reservations/pacing?site_id=site-123&business_date=2024-01-15",
            headers=auth_headers,
        )
        
        assert response.status_code == 200
        data = response.json()
        assert "site_id" in data
        assert "business_date" in data
        assert "buckets" in data
        assert isinstance(data["buckets"], list)
        assert data["site_id"] == "site-123"
        assert data["business_date"] == "2024-01-15"

    @patch("hospo_dash_api.app.get_bigquery_client")
    @patch("hospo_dash_api.app.get_marts_dataset")
    def test_endpoint_returns_bucket_fields(
        self,
        mock_get_dataset: MagicMock,
        mock_get_client: MagicMock,
        client: TestClient,
        auth_headers: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Test that each bucket contains time_bucket, booked_covers,
        and cumulative_booked_covers."""
        monkeypatch.setenv("DEV_JWT_SECRET", "secret")
        mock_get_dataset.return_value = "hospo_marts"
        
        mock_row = MagicMock()
        mock_row.time_bucket = None
        mock_row.booked_covers = 25
        mock_row.cumulative_booked_covers = 100
        
        mock_result = MagicMock()
        mock_result.__iter__ = MagicMock(return_value=iter([mock_row]))
        
        mock_query_job = MagicMock()
        mock_query_job.result.return_value = mock_result
        
        mock_bq_client = MagicMock()
        mock_bq_client.query.return_value = mock_query_job
        mock_get_client.return_value = mock_bq_client
        
        response = client.get(
            "/v1/dashboard/reservations/pacing?site_id=site-123&business_date=2024-01-15",
            headers=auth_headers,
        )
        
        assert response.status_code == 200
        data = response.json()
        bucket = data["buckets"][0]
        assert "time_bucket" in bucket
        assert "booked_covers" in bucket
        assert "cumulative_booked_covers" in bucket

    @patch("hospo_dash_api.app.get_bigquery_client")
    @patch("hospo_dash_api.app.get_marts_dataset")
    def test_endpoint_queries_correct_table(
        self,
        mock_get_dataset: MagicMock,
        mock_get_client: MagicMock,
        client: TestClient,
        auth_headers: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Test that the endpoint queries the correct BigQuery table."""
        monkeypatch.setenv("DEV_JWT_SECRET", "secret")
        mock_get_dataset.return_value = "hospo_marts"
        
        mock_row = MagicMock()
        mock_row.time_bucket = None
        mock_row.booked_covers = 0
        mock_row.cumulative_booked_covers = 0
        
        mock_result = MagicMock()
        mock_result.__iter__ = MagicMock(return_value=iter([mock_row]))
        
        mock_query_job = MagicMock()
        mock_query_job.result.return_value = mock_result
        
        mock_bq_client = MagicMock()
        mock_bq_client.query.return_value = mock_query_job
        mock_get_client.return_value = mock_bq_client
        
        response = client.get(
            "/v1/dashboard/reservations/pacing?site_id=site-123",
            headers=auth_headers,
        )
        
        assert response.status_code == 200
        
        # Verify the query was called and contains correct table
        call_args = mock_bq_client.query.call_args
        query_string = call_args[0][0]
        assert "agg_reservations_pacing_15m" in query_string

    @patch("hospo_dash_api.app.get_bigquery_client")
    @patch("hospo_dash_api.app.get_marts_dataset")
    def test_endpoint_includes_required_filters(
        self,
        mock_get_dataset: MagicMock,
        mock_get_client: MagicMock,
        client: TestClient,
        auth_headers: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Test that the SQL query includes site_id, business_date, and tenant_id filters."""
        monkeypatch.setenv("DEV_JWT_SECRET", "secret")
        mock_get_dataset.return_value = "hospo_marts"
        
        mock_row = MagicMock()
        mock_row.time_bucket = None
        mock_row.booked_covers = 0
        mock_row.cumulative_booked_covers = 0
        
        mock_result = MagicMock()
        mock_result.__iter__ = MagicMock(return_value=iter([mock_row]))
        
        mock_query_job = MagicMock()
        mock_query_job.result.return_value = mock_result
        
        mock_bq_client = MagicMock()
        mock_bq_client.query.return_value = mock_query_job
        mock_get_client.return_value = mock_bq_client
        
        site_id = "site-abc-123"
        business_date = "2024-01-15"
        
        response = client.get(
            f"/v1/dashboard/reservations/pacing?site_id={site_id}&business_date={business_date}",
            headers=auth_headers,
        )
        
        assert response.status_code == 200
        
        # Verify query contains required filters
        call_args = mock_bq_client.query.call_args
        query_string = call_args[0][0]
        job_config = call_args[1]["job_config"]
        
        assert "site_id = @site_id" in query_string
        assert "business_date = @business_date" in query_string
        assert "tenant_id = @tenant_id" in query_string
        
        # Check query parameters
        params = job_config.query_parameters
        params_dict = {p.name: p.value for p in params}
        assert params_dict["site_id"] == site_id
        assert params_dict["business_date"] == business_date
        assert params_dict["tenant_id"] == "00000000-0000-0000-0000-000000000002"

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
        """Test that the endpoint returns empty buckets when no data is found."""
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
            "/v1/dashboard/reservations/pacing?site_id=site-123&business_date=2024-01-15",
            headers=auth_headers,
        )
        
        assert response.status_code == 200
        data = response.json()
        assert data["buckets"] == []
