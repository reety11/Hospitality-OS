"""Tests for pubs lead list/detail API endpoints."""

import csv
from collections.abc import Sequence
from datetime import date, datetime
from io import StringIO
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


def _query_job(rows: Sequence[object]) -> MagicMock:
    query_job = MagicMock()
    query_job.result.return_value = list(rows)
    return query_job


class TestPubsLeadsEndpoint:
    """Tests for GET /api/v1/pubs/leads."""

    def test_requires_auth(self, client: TestClient) -> None:
        response = client.get("/api/v1/pubs/leads")
        assert response.status_code == 401

    @patch("hospo_dash_api.app.get_bigquery_client")
    @patch("hospo_dash_api.app.get_marts_dataset")
    def test_returns_ranked_leads_with_filters(
        self,
        mock_get_dataset: MagicMock,
        mock_get_client: MagicMock,
        client: TestClient,
        auth_headers: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("DEV_JWT_SECRET", "secret")
        mock_get_dataset.return_value = "hospo_marts"

        lead_row = {
            "premises_id": "prem-001",
            "name": "The Fox",
            "address_full": "1 High Street",
            "postcode": "SW1A 1AA",
            "borough": "Camden",
            "status": "open",
            "lat": 51.501,
            "lon": -0.141,
            "target_type": "operating_independent",
            "score_total": 0.82,
            "reason_summary": "OSM tag indicates still open",
            "computed_at": datetime(2024, 1, 15, 10, 0, 0),
            "licence_holder_name": "Fox Operations Ltd",
            "company_number": "12345678",
        }
        mock_bq_client = MagicMock()
        mock_bq_client.query.return_value = _query_job([lead_row])
        mock_get_client.return_value = mock_bq_client

        response = client.get(
            "/api/v1/pubs/leads"
            "?target_type=operating_independent"
            "&min_score=0.7"
            "&borough=Camden"
            "&status=open"
            "&limit=10"
            "&offset=5",
            headers=auth_headers,
        )

        assert response.status_code == 200
        payload = response.json()
        assert payload["limit"] == 10
        assert payload["offset"] == 5
        assert len(payload["items"]) == 1
        assert payload["items"][0]["premises_id"] == "prem-001"
        assert payload["items"][0]["score_total"] == 0.82
        assert payload["items"][0]["licence_holder_name"] == "Fox Operations Ltd"
        assert payload["items"][0]["company_number"] == "12345678"

        call_args = mock_bq_client.query.call_args
        assert call_args is not None
        query_string = call_args[0][0]
        job_config = call_args[1]["job_config"]
        params = {param.name: param.value for param in job_config.query_parameters}

        assert "@target_type" in query_string
        assert "@min_score" in query_string
        assert "@borough" in query_string
        assert "@status" in query_string
        assert params["target_type"] == "operating_independent"
        assert params["min_score"] == 0.7
        assert params["borough"] == "Camden"
        assert params["status"] == "open"
        assert params["limit"] == 10
        assert params["offset"] == 5


class TestPubsLeadsCsvEndpoint:
    """Tests for GET /api/v1/pubs/leads.csv."""

    def test_requires_auth(self, client: TestClient) -> None:
        response = client.get("/api/v1/pubs/leads.csv")
        assert response.status_code == 401

    @patch("hospo_dash_api.app.get_bigquery_client")
    @patch("hospo_dash_api.app.get_marts_dataset")
    def test_returns_csv_with_expected_columns_and_rows(
        self,
        mock_get_dataset: MagicMock,
        mock_get_client: MagicMock,
        client: TestClient,
        auth_headers: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("DEV_JWT_SECRET", "secret")
        mock_get_dataset.return_value = "hospo_marts"

        rows = [
            {
                "premises_id": "prem-001",
                "name": 'The "Fox"',
                "address_full": "1 High Street, Camden",
                "postcode": "SW1A 1AA",
                "borough": "Camden",
                "status": "open",
                "lat": 51.501,
                "lon": -0.141,
                "target_type": "operating_independent",
                "score_total": 0.82,
                "reason_summary": 'Strong "open" signal, local demand',
                "computed_at": datetime(2024, 1, 15, 10, 0, 0),
                "licence_holder_name": "Fox Operations Ltd",
                "company_number": "12345678",
            },
            {
                "premises_id": "prem-002",
                "name": "The Swan",
                "address_full": "2 Market Road",
                "postcode": "E1 6AN",
                "borough": "Tower Hamlets",
                "status": "closed",
                "lat": 51.521,
                "lon": -0.071,
                "target_type": "recently_closed",
                "score_total": 0.91,
                "reason_summary": "Closed marker seen recently",
                "computed_at": datetime(2024, 1, 15, 11, 0, 0),
                "licence_holder_name": None,
                "company_number": None,
            },
        ]
        mock_bq_client = MagicMock()
        mock_bq_client.query.return_value = _query_job(rows)
        mock_get_client.return_value = mock_bq_client

        response = client.get(
            "/api/v1/pubs/leads.csv"
            "?target_type=operating_independent"
            "&min_score=0.7"
            "&borough=Camden"
            "&status=open"
            "&limit=10"
            "&offset=5",
            headers=auth_headers,
        )

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")
        assert response.headers["content-disposition"] == (
            "attachment; filename=pubs_leads.csv"
        )

        parsed_rows = list(csv.reader(StringIO(response.text)))
        assert parsed_rows[0] == [
            "premises_id",
            "name",
            "address",
            "postcode",
            "borough",
            "lat",
            "lon",
            "target_type",
            "score_total",
            "reason_summary",
            "licence_holder_name",
            "company_number",
        ]
        assert parsed_rows[1] == [
            "prem-001",
            'The "Fox"',
            "1 High Street, Camden",
            "SW1A 1AA",
            "Camden",
            "51.501",
            "-0.141",
            "operating_independent",
            "0.82",
            'Strong "open" signal, local demand',
            "Fox Operations Ltd",
            "12345678",
        ]
        assert parsed_rows[2] == [
            "prem-002",
            "The Swan",
            "2 Market Road",
            "E1 6AN",
            "Tower Hamlets",
            "51.521",
            "-0.071",
            "recently_closed",
            "0.91",
            "Closed marker seen recently",
            "",
            "",
        ]

        call_args = mock_bq_client.query.call_args
        assert call_args is not None
        query_string = call_args[0][0]
        job_config = call_args[1]["job_config"]
        params = {param.name: param.value for param in job_config.query_parameters}

        assert "@target_type" in query_string
        assert "@min_score" in query_string
        assert "@borough" in query_string
        assert "@status" in query_string
        assert params["target_type"] == "operating_independent"
        assert params["min_score"] == 0.7
        assert params["borough"] == "Camden"
        assert params["status"] == "open"
        assert params["limit"] == 10
        assert params["offset"] == 5


class TestPubsPremisesDetailEndpoint:
    """Tests for GET /api/v1/pubs/premises/{premises_id}."""

    def test_requires_auth(self, client: TestClient) -> None:
        response = client.get("/api/v1/pubs/premises/prem-001")
        assert response.status_code == 401

    @patch("hospo_dash_api.app.get_bigquery_client")
    @patch("hospo_dash_api.app.get_marts_dataset")
    def test_returns_full_premises_detail(
        self,
        mock_get_dataset: MagicMock,
        mock_get_client: MagicMock,
        client: TestClient,
        auth_headers: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("DEV_JWT_SECRET", "secret")
        mock_get_dataset.return_value = "hospo_marts"

        premises_rows = [
            {
                "premises_id": "prem-001",
                "name": "The Fox",
                "address_full": "1 High Street",
                "postcode": "SW1A 1AA",
                "borough": "Camden",
                "status": "open",
                "lat": 51.501,
                "lon": -0.141,
                "last_seen_at": datetime(2024, 1, 15, 12, 0, 0),
            }
        ]
        sources_rows = [
            {
                "source_system": "osm",
                "source_record_id": "node:123",
                "source_name": "The Fox",
                "source_payload": {"amenity": "pub"},
                "match_confidence": 0.9,
                "match_method": "postcode+address",
                "observed_at": datetime(2024, 1, 14, 9, 0, 0),
                "created_at": datetime(2024, 1, 15, 10, 0, 0),
            }
        ]
        signals_rows = [
            {
                "signal_type": "osm_status",
                "signal_value": "open",
                "signal_confidence": 0.8,
                "is_primary": True,
                "source": "osm",
                "source_id": "node:123",
                "numeric_value": None,
                "signal_payload": {"tag": "open"},
                "observed_at": datetime(2024, 1, 14, 9, 0, 0),
                "created_at": datetime(2024, 1, 15, 10, 0, 0),
            }
        ]
        company_rows = [
            {
                "company_id": "cmp-001",
                "company_number": "12345678",
                "relationship_type": "licence_holder",
                "confidence_score": 0.95,
                "match_method": "rule_based",
                "match_score": 0.91,
                "match_explanation": "High name similarity",
                "matched_at": datetime(2024, 1, 15, 11, 30, 0),
                "company_name": "Fox Operations Ltd",
                "status": "active",
                "registered_address": "1 High Street, London",
                "sic_codes": ["56302"],
            }
        ]
        ranking_rows = [
            {
                "target_type": "operating_independent",
                "score_total": 0.82,
                "reason_summary": "OSM tag indicates still open",
                "score_components_json": {"version": "v1"},
                "computed_at": datetime(2024, 1, 15, 12, 0, 0),
            },
            {
                "target_type": "recently_closed",
                "score_total": 0.21,
                "reason_summary": "No strong ranking signals.",
                "score_components_json": {"version": "v1"},
                "computed_at": datetime(2024, 1, 15, 12, 0, 0),
            },
        ]

        mock_bq_client = MagicMock()
        mock_bq_client.query.side_effect = [
            _query_job(premises_rows),
            _query_job(sources_rows),
            _query_job(signals_rows),
            _query_job(company_rows),
            _query_job(ranking_rows),
        ]
        mock_get_client.return_value = mock_bq_client

        response = client.get("/api/v1/pubs/premises/prem-001", headers=auth_headers)

        assert response.status_code == 200
        payload = response.json()
        assert payload["premises_id"] == "prem-001"
        assert payload["name"] == "The Fox"
        assert len(payload["linked_sources"]) == 1
        assert len(payload["signals"]) == 1
        assert payload["linked_company"]["company_number"] == "12345678"
        assert len(payload["latest_rankings"]) == 2
        assert payload["latest_rankings"][0]["target_type"] == "operating_independent"

        assert mock_bq_client.query.call_count == 5
        for call in mock_bq_client.query.call_args_list:
            params = {param.name: param.value for param in call[1]["job_config"].query_parameters}
            assert params["premises_id"] == "prem-001"

    @patch("hospo_dash_api.app.get_bigquery_client")
    @patch("hospo_dash_api.app.get_marts_dataset")
    def test_returns_404_when_premises_missing(
        self,
        mock_get_dataset: MagicMock,
        mock_get_client: MagicMock,
        client: TestClient,
        auth_headers: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("DEV_JWT_SECRET", "secret")
        mock_get_dataset.return_value = "hospo_marts"

        mock_bq_client = MagicMock()
        mock_bq_client.query.return_value = _query_job([])
        mock_get_client.return_value = mock_bq_client

        response = client.get("/api/v1/pubs/premises/does-not-exist", headers=auth_headers)

        assert response.status_code == 404
        assert "does-not-exist" in response.json()["detail"]


class TestPubsPremisesNotesEndpoints:
    """Tests for GET/POST /api/v1/pubs/premises/{premises_id}/notes."""

    def test_get_requires_auth(self, client: TestClient) -> None:
        response = client.get("/api/v1/pubs/premises/prem-001/notes")
        assert response.status_code == 401

    def test_post_requires_auth(self, client: TestClient) -> None:
        response = client.post("/api/v1/pubs/premises/prem-001/notes", json={})
        assert response.status_code == 401

    @patch("hospo_dash_api.app.get_bigquery_client")
    @patch("hospo_dash_api.app.get_marts_dataset")
    def test_get_returns_existing_notes(
        self,
        mock_get_dataset: MagicMock,
        mock_get_client: MagicMock,
        client: TestClient,
        auth_headers: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("DEV_JWT_SECRET", "secret")
        mock_get_dataset.return_value = "hospo_marts"

        notes_row = {
            "premises_id": "prem-001",
            "stage": "contacted",
            "notes": "Left voicemail",
            "tenure": "freehold",
            "title_number": "LN123456",
            "freehold_likelihood": 0.9,
            "asking_price_gbp": 1750000.0,
            "broker": "West End Leisure",
            "last_title_check_date": date(2024, 1, 15),
            "updated_at": datetime(2024, 1, 16, 9, 30, 0),
            "updated_by": "operator",
        }
        mock_bq_client = MagicMock()
        mock_bq_client.query.return_value = _query_job([notes_row])
        mock_get_client.return_value = mock_bq_client

        response = client.get("/api/v1/pubs/premises/prem-001/notes", headers=auth_headers)

        assert response.status_code == 200
        payload = response.json()
        assert payload["premises_id"] == "prem-001"
        assert payload["stage"] == "contacted"
        assert payload["notes"] == "Left voicemail"
        assert payload["tenure"] == "freehold"
        assert payload["title_number"] == "LN123456"
        assert payload["freehold_likelihood"] == 0.9
        assert payload["asking_price_gbp"] == 1750000.0
        assert payload["broker"] == "West End Leisure"
        assert payload["last_title_check_date"] == "2024-01-15"
        assert payload["updated_by"] == "operator"

        call_args = mock_bq_client.query.call_args
        assert call_args is not None
        query_string = call_args[0][0]
        params = {
            param.name: param.value for param in call_args[1]["job_config"].query_parameters
        }
        assert "pubs_lead_notes" in query_string
        assert params["premises_id"] == "prem-001"

    @patch("hospo_dash_api.app.get_bigquery_client")
    @patch("hospo_dash_api.app.get_marts_dataset")
    def test_post_upserts_notes_with_merge_query(
        self,
        mock_get_dataset: MagicMock,
        mock_get_client: MagicMock,
        client: TestClient,
        auth_headers: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("DEV_JWT_SECRET", "secret")
        mock_get_dataset.return_value = "hospo_marts"

        mock_bq_client = MagicMock()
        mock_bq_client.query.return_value = _query_job([])
        mock_get_client.return_value = mock_bq_client

        response = client.post(
            "/api/v1/pubs/premises/prem-001/notes",
            headers=auth_headers,
            json={
                "stage": "in_diligence",
                "notes": "Waiting for trading statements.",
            },
        )

        assert response.status_code == 200
        payload = response.json()
        assert payload["premises_id"] == "prem-001"
        assert payload["stage"] == "in_diligence"
        assert payload["notes"] == "Waiting for trading statements."
        assert payload["tenure"] is None
        assert payload["title_number"] is None
        assert payload["freehold_likelihood"] is None
        assert payload["asking_price_gbp"] is None
        assert payload["broker"] is None
        assert payload["last_title_check_date"] is None
        assert payload["updated_by"] == "operator"
        assert payload["updated_at"] is not None

        call_args = mock_bq_client.query.call_args
        assert call_args is not None
        query_string = call_args[0][0]
        params = {
            param.name: param.value for param in call_args[1]["job_config"].query_parameters
        }
        assert "MERGE" in query_string
        assert "pubs_lead_notes" in query_string
        assert params["premises_id"] == "prem-001"
        assert params["stage"] == "in_diligence"
        assert params["notes"] == "Waiting for trading statements."
        assert params["tenure"] is None
        assert params["title_number"] is None
        assert params["freehold_likelihood"] is None
        assert params["asking_price_gbp"] is None
        assert params["broker"] is None
        assert params["last_title_check_date"] is None
        assert params["updated_by"] == "operator"
        assert params["updated_at"] is not None

    @patch("hospo_dash_api.app.get_bigquery_client")
    @patch("hospo_dash_api.app.get_marts_dataset")
    def test_post_upserts_research_fields(
        self,
        mock_get_dataset: MagicMock,
        mock_get_client: MagicMock,
        client: TestClient,
        auth_headers: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("DEV_JWT_SECRET", "secret")
        mock_get_dataset.return_value = "hospo_marts"

        mock_bq_client = MagicMock()
        mock_bq_client.query.return_value = _query_job([])
        mock_get_client.return_value = mock_bq_client

        response = client.post(
            "/api/v1/pubs/premises/prem-001/notes",
            headers=auth_headers,
            json={
                "stage": "contacted",
                "notes": "Broker confirms active listing.",
                "tenure": "leasehold",
                "title_number": "AGL998877",
                "freehold_likelihood": 0.42,
                "asking_price_gbp": 875000,
                "broker": "City Inns Brokerage",
                "last_title_check_date": "2024-02-01",
                "updated_by": "researcher",
            },
        )

        assert response.status_code == 200
        payload = response.json()
        assert payload["tenure"] == "leasehold"
        assert payload["title_number"] == "AGL998877"
        assert payload["freehold_likelihood"] == 0.42
        assert payload["asking_price_gbp"] == 875000.0
        assert payload["broker"] == "City Inns Brokerage"
        assert payload["last_title_check_date"] == "2024-02-01"
        assert payload["updated_by"] == "researcher"

        call_args = mock_bq_client.query.call_args
        assert call_args is not None
        params = {
            param.name: param.value for param in call_args[1]["job_config"].query_parameters
        }
        assert params["tenure"] == "leasehold"
        assert params["title_number"] == "AGL998877"
        assert params["freehold_likelihood"] == 0.42
        assert params["asking_price_gbp"] == 875000.0
        assert params["broker"] == "City Inns Brokerage"
        assert params["last_title_check_date"] == date(2024, 2, 1)
        assert params["updated_by"] == "researcher"
