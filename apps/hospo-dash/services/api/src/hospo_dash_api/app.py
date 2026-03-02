import csv
from datetime import date, datetime, timezone
from io import StringIO
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Query, Response
from google.cloud import bigquery
from pydantic import BaseModel
from sqlalchemy import select

from hospo_dash_api.auth import AuthContext, require_auth
from hospo_dash_api.bigquery import get_bigquery_client, get_marts_dataset
from hospo_dash_api.db import DbHealthResult, check_db_health, get_engine
from hospo_dash_api.models import Site, User


def _build_info() -> dict[str, str]:
    # Populated in container build; safe defaults for local dev.
    return {
        "git_sha": "dev",
        "build_time": "dev",
    }


class VersionResponse(BaseModel):
    git_sha: str
    build_time: str


class MeResponse(BaseModel):
    user_id: UUID
    tenant_id: UUID


class SiteResponse(BaseModel):
    id: UUID
    name: str


class DashboardOverviewResponse(BaseModel):
    business_date: date
    net_sales: float
    gross_sales: float
    total_checks: int
    avg_check_value: float
    booked_covers: int


class IntradaySalesBucket(BaseModel):
    """Represents a 15-minute sales bucket."""
    time_bucket: str  # HH:MM format for the start of the bucket
    net_sales: float
    cumulative_net_sales: float


class IntradaySalesResponse(BaseModel):
    """Response for intraday sales pacing endpoint."""
    site_id: str
    business_date: date
    buckets: list[IntradaySalesBucket]


class ReservationPacingBucket(BaseModel):
    """Represents a 15-minute reservation pacing bucket."""
    time_bucket: str  # HH:MM format for the start of the bucket
    booked_covers: int
    cumulative_booked_covers: int


class ReservationsPacingResponse(BaseModel):
    """Response for reservation pacing endpoint."""
    site_id: str
    business_date: date
    buckets: list[ReservationPacingBucket]


class PubsLeadRow(BaseModel):
    premises_id: str
    name: str | None
    address: str | None
    postcode: str | None
    borough: str | None
    status: str | None
    lat: float | None
    lon: float | None
    target_type: str
    score_total: float
    reason_summary: str | None
    computed_at: datetime | None
    licence_holder_name: str | None
    company_number: str | None


class PubsLeadsResponse(BaseModel):
    items: list[PubsLeadRow]
    limit: int
    offset: int


class PubsPremisesSourceRow(BaseModel):
    source_system: str
    source_record_id: str
    source_name: str | None
    source_payload: Any | None
    match_confidence: float | None
    match_method: str | None
    observed_at: datetime | None
    created_at: datetime | None


class PubsSignalRow(BaseModel):
    signal_type: str
    signal_value: str | None
    signal_confidence: float | None
    is_primary: bool | None
    source: str | None
    source_id: str | None
    numeric_value: float | None
    signal_payload: Any | None
    observed_at: datetime | None
    created_at: datetime | None


class PubsLinkedCompany(BaseModel):
    company_id: str
    company_number: str | None
    company_name: str | None
    status: str | None
    registered_address: str | None
    sic_codes: list[str]
    relationship_type: str | None
    confidence_score: float | None
    match_method: str | None
    match_score: float | None
    match_explanation: str | None
    matched_at: datetime | None


class PubsRankingRow(BaseModel):
    target_type: str
    score_total: float | None
    reason_summary: str | None
    score_components_json: Any | None
    computed_at: datetime | None


class PubsPremisesDetailResponse(BaseModel):
    premises_id: str
    name: str | None
    address: str | None
    postcode: str | None
    borough: str | None
    status: str | None
    lat: float | None
    lon: float | None
    last_seen_at: datetime | None
    linked_sources: list[PubsPremisesSourceRow]
    signals: list[PubsSignalRow]
    linked_company: PubsLinkedCompany | None
    latest_rankings: list[PubsRankingRow]


class PubsPremisesNotesRequest(BaseModel):
    stage: str | None = None
    notes: str | None = None
    tenure: str | None = None
    title_number: str | None = None
    freehold_likelihood: float | None = None
    asking_price_gbp: float | None = None
    broker: str | None = None
    last_title_check_date: date | None = None
    updated_by: str | None = None


class PubsPremisesNotesResponse(BaseModel):
    premises_id: str
    stage: str | None
    notes: str | None
    tenure: str | None
    title_number: str | None
    freehold_likelihood: float | None
    asking_price_gbp: float | None
    broker: str | None
    last_title_check_date: date | None
    updated_at: datetime | None
    updated_by: str | None


_PUBS_NOTES_ALLOWED_STAGES = {
    "shortlisted",
    "contacted",
    "in_diligence",
    "pass",
}
_PUBS_NOTES_ALLOWED_TENURES = {
    "freehold",
    "leasehold",
    "unknown",
}


def _row_value(row: object, field_name: str) -> Any:
    if isinstance(row, dict):
        return row.get(field_name)

    get_method = getattr(row, "get", None)
    if callable(get_method):
        return get_method(field_name)

    try:
        return row[field_name]  # type: ignore[index]
    except Exception:
        return getattr(row, field_name, None)


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (float, int)):
        return float(value)
    try:
        return float(str(value).strip())
    except ValueError:
        return None


def _to_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _get_bigquery_dependencies() -> tuple[bigquery.Client, str]:
    try:
        client = get_bigquery_client()
        dataset = get_marts_dataset()
    except Exception as err:
        raise HTTPException(status_code=503, detail=f"BigQuery unavailable: {str(err)}") from err
    return client, dataset


def _execute_query(
    *,
    client: bigquery.Client,
    query: str,
    query_params: list[bigquery.ScalarQueryParameter],
) -> list[object]:
    try:
        query_job = client.query(
            query,
            job_config=bigquery.QueryJobConfig(query_parameters=query_params),
        )
        return list(query_job.result())
    except Exception as err:
        raise HTTPException(status_code=500, detail=f"BigQuery query failed: {str(err)}") from err


def _pubs_leads_query(dataset: str) -> str:
    return f"""
WITH latest_company AS (
  SELECT
    premises_id,
    company_number
  FROM `{dataset}.pubs_premises_company_links`
  WHERE premises_id IS NOT NULL
  QUALIFY ROW_NUMBER() OVER (
    PARTITION BY premises_id
    ORDER BY matched_at DESC, linked_at DESC, created_at DESC
  ) = 1
),
latest_licensing AS (
  SELECT
    ps.premises_id,
    rl.licence_holder_name
  FROM `{dataset}.pubs_premises_sources` AS ps
  JOIN `{dataset}.pubs_raw_licences` AS rl
    ON ps.source_system = 'licensing'
    AND ps.source_record_id = COALESCE(rl.licence_ref, rl.row_hash)
  WHERE rl.licence_holder_name IS NOT NULL
    AND TRIM(rl.licence_holder_name) != ''
  QUALIFY ROW_NUMBER() OVER (
    PARTITION BY ps.premises_id
    ORDER BY rl.ingested_at DESC
  ) = 1
)
SELECT
  rankings.premises_id,
  premises.name,
  premises.address_full,
  premises.postcode,
  premises.borough,
  premises.status,
  premises.lat,
  premises.lon,
  rankings.target_type,
  rankings.score_total,
  rankings.reason_summary,
  rankings.computed_at,
  latest_licensing.licence_holder_name,
  latest_company.company_number
FROM `{dataset}.pubs_rankings_current` AS rankings
JOIN `{dataset}.pubs_premises` AS premises
  ON premises.premises_id = rankings.premises_id
LEFT JOIN latest_licensing
  ON latest_licensing.premises_id = rankings.premises_id
LEFT JOIN latest_company
  ON latest_company.premises_id = rankings.premises_id
WHERE (@target_type IS NULL OR rankings.target_type = @target_type)
  AND (@min_score IS NULL OR rankings.score_total >= @min_score)
  AND (@borough IS NULL OR LOWER(COALESCE(premises.borough, '')) = LOWER(@borough))
  AND (@status IS NULL OR LOWER(COALESCE(premises.status, '')) = LOWER(@status))
ORDER BY rankings.score_total DESC, rankings.computed_at DESC, rankings.premises_id ASC
LIMIT @limit
OFFSET @offset
""".strip()


def _fetch_pubs_leads(
    *,
    client: bigquery.Client,
    dataset: str,
    target_type: str | None,
    min_score: float | None,
    borough: str | None,
    status: str | None,
    limit: int,
    offset: int,
) -> list[PubsLeadRow]:
    query_params = [
        bigquery.ScalarQueryParameter("target_type", "STRING", target_type),
        bigquery.ScalarQueryParameter("min_score", "FLOAT64", min_score),
        bigquery.ScalarQueryParameter("borough", "STRING", borough),
        bigquery.ScalarQueryParameter("status", "STRING", status),
        bigquery.ScalarQueryParameter("limit", "INT64", limit),
        bigquery.ScalarQueryParameter("offset", "INT64", offset),
    ]
    rows = _execute_query(
        client=client,
        query=_pubs_leads_query(dataset),
        query_params=query_params,
    )

    return [
        PubsLeadRow(
            premises_id=str(_row_value(row, "premises_id")),
            name=_to_str(_row_value(row, "name")),
            address=_to_str(_row_value(row, "address_full")),
            postcode=_to_str(_row_value(row, "postcode")),
            borough=_to_str(_row_value(row, "borough")),
            status=_to_str(_row_value(row, "status")),
            lat=_to_float(_row_value(row, "lat")),
            lon=_to_float(_row_value(row, "lon")),
            target_type=str(_row_value(row, "target_type")),
            score_total=_to_float(_row_value(row, "score_total")) or 0.0,
            reason_summary=_to_str(_row_value(row, "reason_summary")),
            computed_at=_row_value(row, "computed_at"),
            licence_holder_name=_to_str(_row_value(row, "licence_holder_name")),
            company_number=_to_str(_row_value(row, "company_number")),
        )
        for row in rows
    ]


def _pubs_leads_csv(items: list[PubsLeadRow]) -> str:
    buffer = StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(
        [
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
    )
    for item in items:
        writer.writerow(
            [
                item.premises_id,
                item.name,
                item.address,
                item.postcode,
                item.borough,
                item.lat,
                item.lon,
                item.target_type,
                item.score_total,
                item.reason_summary,
                item.licence_holder_name,
                item.company_number,
            ]
        )
    return buffer.getvalue()


def _pubs_notes_select_query(dataset: str) -> str:
    return f"""
SELECT
  premises_id,
  stage,
  notes,
  tenure,
  title_number,
  freehold_likelihood,
  asking_price_gbp,
  broker,
  last_title_check_date,
  updated_at,
  updated_by
FROM `{dataset}.pubs_lead_notes`
WHERE premises_id = @premises_id
ORDER BY updated_at DESC
LIMIT 1
""".strip()


def _pubs_notes_upsert_query(dataset: str) -> str:
    return f"""
MERGE `{dataset}.pubs_lead_notes` AS target
USING (
  SELECT
    @premises_id AS premises_id,
    @stage AS stage,
    @notes AS notes,
    @tenure AS tenure,
    @title_number AS title_number,
    @freehold_likelihood AS freehold_likelihood,
    @asking_price_gbp AS asking_price_gbp,
    @broker AS broker,
    @last_title_check_date AS last_title_check_date,
    @updated_at AS updated_at,
    @updated_by AS updated_by
) AS source
ON target.premises_id = source.premises_id
WHEN MATCHED THEN
  UPDATE SET
    stage = source.stage,
    notes = source.notes,
    tenure = source.tenure,
    title_number = source.title_number,
    freehold_likelihood = source.freehold_likelihood,
    asking_price_gbp = source.asking_price_gbp,
    broker = source.broker,
    last_title_check_date = source.last_title_check_date,
    updated_at = source.updated_at,
    updated_by = source.updated_by
WHEN NOT MATCHED THEN
  INSERT (
    premises_id,
    stage,
    notes,
    tenure,
    title_number,
    freehold_likelihood,
    asking_price_gbp,
    broker,
    last_title_check_date,
    updated_at,
    updated_by
  )
  VALUES (
    source.premises_id,
    source.stage,
    source.notes,
    source.tenure,
    source.title_number,
    source.freehold_likelihood,
    source.asking_price_gbp,
    source.broker,
    source.last_title_check_date,
    source.updated_at,
    source.updated_by
  )
""".strip()


def _normalize_notes_stage(stage: str | None) -> str | None:
    normalized_stage = _to_str(stage)
    if normalized_stage is None:
        return None
    normalized_stage = normalized_stage.lower()
    if normalized_stage not in _PUBS_NOTES_ALLOWED_STAGES:
        raise HTTPException(
            status_code=422,
            detail=(
                "Invalid stage value. Allowed values: "
                f"{', '.join(sorted(_PUBS_NOTES_ALLOWED_STAGES))}"
            ),
        )
    return normalized_stage


def _normalize_notes_tenure(tenure: str | None) -> str | None:
    normalized_tenure = _to_str(tenure)
    if normalized_tenure is None:
        return None
    normalized_tenure = normalized_tenure.lower()
    if normalized_tenure not in _PUBS_NOTES_ALLOWED_TENURES:
        raise HTTPException(
            status_code=422,
            detail=(
                "Invalid tenure value. Allowed values: "
                f"{', '.join(sorted(_PUBS_NOTES_ALLOWED_TENURES))}"
            ),
        )
    return normalized_tenure


def _normalize_zero_to_one(value: float | None, *, field_name: str) -> float | None:
    normalized_value = _to_float(value)
    if normalized_value is None:
        return None
    if normalized_value < 0 or normalized_value > 1:
        raise HTTPException(
            status_code=422,
            detail=f"{field_name} must be between 0 and 1.",
        )
    return normalized_value


def create_app() -> FastAPI:
    app = FastAPI(title="HospoDash API")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/db")
    def health_db() -> DbHealthResult:
        return check_db_health()

    @app.get("/v1/ping")
    def ping(auth: Annotated[AuthContext, Depends(require_auth)]) -> dict[str, str]:
        return {"status": "ok", "user_id": auth.user_id, "tenant_id": auth.tenant_id}

    @app.get("/v1/me")
    def me(auth: Annotated[AuthContext, Depends(require_auth)]) -> MeResponse:
        try:
            engine = get_engine()
        except RuntimeError:
            return MeResponse(user_id=UUID(auth.user_id), tenant_id=UUID(auth.tenant_id))

        with engine.connect() as conn:
            stmt = select(User.id, User.tenant_id).where(User.id == UUID(auth.user_id))
            row = conn.execute(stmt).one_or_none()

        if row is None:
            return MeResponse(user_id=UUID(auth.user_id), tenant_id=UUID(auth.tenant_id))

        user_id, tenant_id = row
        return MeResponse(user_id=user_id, tenant_id=tenant_id)

    @app.get("/v1/sites")
    def sites(auth: Annotated[AuthContext, Depends(require_auth)]) -> list[SiteResponse]:
        try:
            engine = get_engine()
        except RuntimeError:
            return []

        with engine.connect() as conn:
            stmt = select(Site.id, Site.name).where(Site.tenant_id == UUID(auth.tenant_id))
            rows = conn.execute(stmt).all()

        return [SiteResponse(id=row.id, name=row.name) for row in rows]

    @app.get("/v1/version")
    def version() -> VersionResponse:
        return VersionResponse(**_build_info())

    @app.get("/v1/dashboard/overview")
    def dashboard_overview(
        auth: Annotated[AuthContext, Depends(require_auth)],
        business_date: date | None = Query(  # noqa: B008
            None, description="Business date in YYYY-MM-DD format"
        ),
    ) -> DashboardOverviewResponse:
        """
        Get dashboard overview metrics for a specific date.
        
        Reads from marts.agg_daily_site_kpis table with tenant isolation.
        """
        # Default to today if not specified
        if business_date is None:
            business_date = datetime.now().date()
        
        try:
            client = get_bigquery_client()
            dataset = get_marts_dataset()
        except Exception as err:
            # In dev/test without BigQuery credentials, raise 503
            raise HTTPException(
                status_code=503,
                detail=f"BigQuery unavailable: {str(err)}",
            ) from err
        
        # Build tenant-scoped query with partition filter on business_date
        query_template = f"""
            SELECT 
                business_date,
                net_sales,
                gross_sales,
                total_checks,
                avg_check_value,
                booked_covers
            FROM `{dataset}.agg_daily_site_kpis`
            WHERE tenant_id = @tenant_id
            AND business_date = @business_date
            LIMIT 1
        """
        
        # Build query parameters for BigQuery
        query_params = [
            bigquery.ScalarQueryParameter("tenant_id", "STRING", auth.tenant_id),
            bigquery.ScalarQueryParameter("business_date", "STRING", business_date.isoformat()),
        ]
        
        try:
            query_job = client.query(
                query_template,
                job_config=bigquery.QueryJobConfig(query_parameters=query_params),
            )
            rows = list(query_job.result())
            row = rows[0] if rows else None
        except Exception as err:
            raise HTTPException(
                status_code=500,
                detail=f"BigQuery query failed: {str(err)}",
            ) from err
        
        if row is None:
            raise HTTPException(
                status_code=404,
                detail=f"No dashboard data found for date {business_date.isoformat()}",
            )
        
        return DashboardOverviewResponse(
            business_date=row.business_date,
            net_sales=float(row.net_sales) if row.net_sales is not None else 0.0,
            gross_sales=float(row.gross_sales) if row.gross_sales is not None else 0.0,
            total_checks=int(row.total_checks) if row.total_checks is not None else 0,
            avg_check_value=float(row.avg_check_value) if row.avg_check_value is not None else 0.0,
            booked_covers=int(row.booked_covers) if row.booked_covers is not None else 0,
        )

    @app.get("/v1/dashboard/sales/intraday", response_model=IntradaySalesResponse)
    def dashboard_sales_intraday(
        auth: Annotated[AuthContext, Depends(require_auth)],
        site_id: str = Query(..., description="Site ID to query data for"),
        business_date: date | None = Query(  # noqa: B008
            None, description="Business date in YYYY-MM-DD format"
        ),
    ) -> IntradaySalesResponse:
        """
        Get intraday sales pacing with 15-minute buckets.
        
        Reads from marts.agg_intraday_sales_15m table with tenant isolation.
        Returns buckets with net_sales and cumulative_net_sales per 15-minute interval.
        """
        # Default to today if not specified
        if business_date is None:
            business_date = datetime.now().date()
        
        try:
            client = get_bigquery_client()
            dataset = get_marts_dataset()
        except Exception as err:
            # In dev/test without BigQuery credentials, raise 503
            raise HTTPException(
                status_code=503,
                detail=f"BigQuery unavailable: {str(err)}",
            ) from err
        
        # Build tenant-scoped query with partition filter on business_date
        # Orders by time_bucket to ensure cumulative calculation is correct
        query_template = f"""
            SELECT 
                site_id,
                business_date,
                time_bucket,
                net_sales,
                cumulative_net_sales
            FROM `{dataset}.agg_intraday_sales_15m`
            WHERE tenant_id = @tenant_id
            AND site_id = @site_id
            AND business_date = @business_date
            ORDER BY time_bucket ASC
        """
        
        # Build query parameters for BigQuery
        query_params = [
            bigquery.ScalarQueryParameter("tenant_id", "STRING", auth.tenant_id),
            bigquery.ScalarQueryParameter("site_id", "STRING", site_id),
            bigquery.ScalarQueryParameter("business_date", "STRING", business_date.isoformat()),
        ]
        
        try:
            query_job = client.query(
                query_template,
                job_config=bigquery.QueryJobConfig(query_parameters=query_params),
            )
            rows = list(query_job.result())
        except Exception as err:
            raise HTTPException(
                status_code=500,
                detail=f"BigQuery query failed: {str(err)}",
            ) from err
        
        # Build response buckets
        buckets = [
            IntradaySalesBucket(
                time_bucket=row.time_bucket.strftime("%H:%M") if row.time_bucket else "",
                net_sales=float(row.net_sales) if row.net_sales is not None else 0.0,
                cumulative_net_sales=(
                    float(row.cumulative_net_sales) if row.cumulative_net_sales is not None else 0.0
                ),
            )
            for row in rows
        ]
        
        return IntradaySalesResponse(
            site_id=site_id,
            business_date=business_date,
            buckets=buckets,
        )

    @app.get("/v1/dashboard/reservations/pacing", response_model=ReservationsPacingResponse)
    def dashboard_reservations_pacing(
        auth: Annotated[AuthContext, Depends(require_auth)],
        site_id: str = Query(..., description="Site ID to query data for"),
        business_date: date | None = Query(  # noqa: B008
            None, description="Business date in YYYY-MM-DD format"
        ),
    ) -> ReservationsPacingResponse:
        """
        Get reservation pacing with 15-minute buckets.
        
        Reads from marts.agg_reservations_pacing_15m table with tenant isolation.
        Returns buckets with booked_covers and cumulative_booked_covers per 15-minute interval.
        """
        # Default to today if not specified
        if business_date is None:
            business_date = datetime.now().date()
        
        try:
            client = get_bigquery_client()
            dataset = get_marts_dataset()
        except Exception as err:
            # In dev/test without BigQuery credentials, raise 503
            raise HTTPException(
                status_code=503,
                detail=f"BigQuery unavailable: {str(err)}",
            ) from err
        
        # Build tenant-scoped query with partition filter on business_date
        # Orders by time_bucket to ensure cumulative calculation is correct
        query_template = f"""
            SELECT 
                site_id,
                business_date,
                time_bucket,
                booked_covers,
                cumulative_booked_covers
            FROM `{dataset}.agg_reservations_pacing_15m`
            WHERE tenant_id = @tenant_id
            AND site_id = @site_id
            AND business_date = @business_date
            ORDER BY time_bucket ASC
        """
        
        # Build query parameters for BigQuery
        query_params = [
            bigquery.ScalarQueryParameter("tenant_id", "STRING", auth.tenant_id),
            bigquery.ScalarQueryParameter("site_id", "STRING", site_id),
            bigquery.ScalarQueryParameter("business_date", "STRING", business_date.isoformat()),
        ]
        
        try:
            query_job = client.query(
                query_template,
                job_config=bigquery.QueryJobConfig(query_parameters=query_params),
            )
            rows = list(query_job.result())
        except Exception as err:
            raise HTTPException(
                status_code=500,
                detail=f"BigQuery query failed: {str(err)}",
            ) from err
        
        # Build response buckets
        buckets = [
            ReservationPacingBucket(
                time_bucket=(
                    row.time_bucket.strftime("%H:%M") if row.time_bucket else ""
                ),
                booked_covers=int(row.booked_covers) if row.booked_covers is not None else 0,
                cumulative_booked_covers=(
                    int(row.cumulative_booked_covers)
                    if row.cumulative_booked_covers is not None
                    else 0
                ),
            )
            for row in rows
        ]
        
        return ReservationsPacingResponse(
            site_id=site_id,
            business_date=business_date,
            buckets=buckets,
        )

    @app.get("/api/v1/pubs/leads", response_model=PubsLeadsResponse)
    def pubs_leads(
        _auth: Annotated[AuthContext, Depends(require_auth)],
        target_type: str | None = Query(None, description="Target type filter."),
        min_score: float | None = Query(
            None, ge=0.0, le=1.0, description="Minimum score threshold."
        ),
        borough: str | None = Query(None, description="Borough filter."),
        status: str | None = Query(None, description="Premises status filter."),
        limit: int = Query(100, ge=1, le=500, description="Maximum rows to return."),
        offset: int = Query(0, ge=0, description="Rows to skip before returning results."),
    ) -> PubsLeadsResponse:
        client, dataset = _get_bigquery_dependencies()
        items = _fetch_pubs_leads(
            client=client,
            dataset=dataset,
            target_type=target_type,
            min_score=min_score,
            borough=borough,
            status=status,
            limit=limit,
            offset=offset,
        )
        return PubsLeadsResponse(items=items, limit=limit, offset=offset)

    @app.get("/api/v1/pubs/leads.csv")
    def pubs_leads_csv(
        _auth: Annotated[AuthContext, Depends(require_auth)],
        target_type: str | None = Query(None, description="Target type filter."),
        min_score: float | None = Query(
            None, ge=0.0, le=1.0, description="Minimum score threshold."
        ),
        borough: str | None = Query(None, description="Borough filter."),
        status: str | None = Query(None, description="Premises status filter."),
        limit: int = Query(100, ge=1, le=500, description="Maximum rows to return."),
        offset: int = Query(0, ge=0, description="Rows to skip before returning results."),
    ) -> Response:
        client, dataset = _get_bigquery_dependencies()
        items = _fetch_pubs_leads(
            client=client,
            dataset=dataset,
            target_type=target_type,
            min_score=min_score,
            borough=borough,
            status=status,
            limit=limit,
            offset=offset,
        )
        return Response(
            content=_pubs_leads_csv(items),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=pubs_leads.csv"},
        )

    @app.get("/api/v1/pubs/premises/{premises_id}", response_model=PubsPremisesDetailResponse)
    def pubs_premises_detail(
        premises_id: str,
        _auth: Annotated[AuthContext, Depends(require_auth)],
    ) -> PubsPremisesDetailResponse:
        client, dataset = _get_bigquery_dependencies()
        premises_query = f"""
SELECT
  premises_id,
  name,
  address_full,
  postcode,
  borough,
  status,
  lat,
  lon,
  last_seen_at
FROM `{dataset}.pubs_premises`
WHERE premises_id = @premises_id
LIMIT 1
""".strip()
        premises_rows = _execute_query(
            client=client,
            query=premises_query,
            query_params=[bigquery.ScalarQueryParameter("premises_id", "STRING", premises_id)],
        )
        if not premises_rows:
            raise HTTPException(
                status_code=404,
                detail=f"No premise found for premises_id {premises_id}",
            )
        premise_row = premises_rows[0]

        sources_query = f"""
SELECT
  source_system,
  source_record_id,
  source_name,
  source_payload,
  match_confidence,
  match_method,
  observed_at,
  created_at
FROM `{dataset}.pubs_premises_sources`
WHERE premises_id = @premises_id
ORDER BY observed_at DESC, created_at DESC
""".strip()
        source_rows = _execute_query(
            client=client,
            query=sources_query,
            query_params=[bigquery.ScalarQueryParameter("premises_id", "STRING", premises_id)],
        )

        signals_query = f"""
SELECT
  signal_type,
  signal_value,
  signal_confidence,
  is_primary,
  source,
  source_id,
  numeric_value,
  signal_payload,
  observed_at,
  created_at
FROM `{dataset}.pubs_signals`
WHERE premises_id = @premises_id
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY signal_type
  ORDER BY is_primary DESC, observed_at DESC, created_at DESC
) = 1
ORDER BY signal_type ASC
""".strip()
        signal_rows = _execute_query(
            client=client,
            query=signals_query,
            query_params=[bigquery.ScalarQueryParameter("premises_id", "STRING", premises_id)],
        )

        company_query = f"""
SELECT
  links.company_id,
  links.company_number,
  links.relationship_type,
  links.confidence_score,
  links.match_method,
  links.match_score,
  links.match_explanation,
  links.matched_at,
  companies.company_name,
  companies.status,
  companies.registered_address,
  companies.sic_codes
FROM `{dataset}.pubs_premises_company_links` AS links
LEFT JOIN `{dataset}.pubs_companies` AS companies
  ON companies.company_id = links.company_id
WHERE links.premises_id = @premises_id
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY links.premises_id
  ORDER BY links.matched_at DESC, links.linked_at DESC, links.created_at DESC
) = 1
""".strip()
        company_rows = _execute_query(
            client=client,
            query=company_query,
            query_params=[bigquery.ScalarQueryParameter("premises_id", "STRING", premises_id)],
        )

        rankings_query = f"""
SELECT
  target_type,
  score_total,
  reason_summary,
  score_components_json,
  computed_at
FROM `{dataset}.pubs_rankings_current`
WHERE premises_id = @premises_id
ORDER BY score_total DESC, target_type ASC
""".strip()
        ranking_rows = _execute_query(
            client=client,
            query=rankings_query,
            query_params=[bigquery.ScalarQueryParameter("premises_id", "STRING", premises_id)],
        )

        linked_company: PubsLinkedCompany | None = None
        if company_rows:
            company_row = company_rows[0]
            raw_sic_codes = _row_value(company_row, "sic_codes")
            sic_codes = raw_sic_codes if isinstance(raw_sic_codes, list) else []
            linked_company = PubsLinkedCompany(
                company_id=str(_row_value(company_row, "company_id")),
                company_number=_to_str(_row_value(company_row, "company_number")),
                company_name=_to_str(_row_value(company_row, "company_name")),
                status=_to_str(_row_value(company_row, "status")),
                registered_address=_to_str(_row_value(company_row, "registered_address")),
                sic_codes=[str(code) for code in sic_codes],
                relationship_type=_to_str(_row_value(company_row, "relationship_type")),
                confidence_score=_to_float(_row_value(company_row, "confidence_score")),
                match_method=_to_str(_row_value(company_row, "match_method")),
                match_score=_to_float(_row_value(company_row, "match_score")),
                match_explanation=_to_str(_row_value(company_row, "match_explanation")),
                matched_at=_row_value(company_row, "matched_at"),
            )

        return PubsPremisesDetailResponse(
            premises_id=str(_row_value(premise_row, "premises_id")),
            name=_to_str(_row_value(premise_row, "name")),
            address=_to_str(_row_value(premise_row, "address_full")),
            postcode=_to_str(_row_value(premise_row, "postcode")),
            borough=_to_str(_row_value(premise_row, "borough")),
            status=_to_str(_row_value(premise_row, "status")),
            lat=_to_float(_row_value(premise_row, "lat")),
            lon=_to_float(_row_value(premise_row, "lon")),
            last_seen_at=_row_value(premise_row, "last_seen_at"),
            linked_sources=[
                PubsPremisesSourceRow(
                    source_system=str(_row_value(row, "source_system")),
                    source_record_id=str(_row_value(row, "source_record_id")),
                    source_name=_to_str(_row_value(row, "source_name")),
                    source_payload=_row_value(row, "source_payload"),
                    match_confidence=_to_float(_row_value(row, "match_confidence")),
                    match_method=_to_str(_row_value(row, "match_method")),
                    observed_at=_row_value(row, "observed_at"),
                    created_at=_row_value(row, "created_at"),
                )
                for row in source_rows
            ],
            signals=[
                PubsSignalRow(
                    signal_type=str(_row_value(row, "signal_type")),
                    signal_value=_to_str(_row_value(row, "signal_value")),
                    signal_confidence=_to_float(_row_value(row, "signal_confidence")),
                    is_primary=_row_value(row, "is_primary"),
                    source=_to_str(_row_value(row, "source")),
                    source_id=_to_str(_row_value(row, "source_id")),
                    numeric_value=_to_float(_row_value(row, "numeric_value")),
                    signal_payload=_row_value(row, "signal_payload"),
                    observed_at=_row_value(row, "observed_at"),
                    created_at=_row_value(row, "created_at"),
                )
                for row in signal_rows
            ],
            linked_company=linked_company,
            latest_rankings=[
                PubsRankingRow(
                    target_type=str(_row_value(row, "target_type")),
                    score_total=_to_float(_row_value(row, "score_total")),
                    reason_summary=_to_str(_row_value(row, "reason_summary")),
                    score_components_json=_row_value(row, "score_components_json"),
                    computed_at=_row_value(row, "computed_at"),
                )
                for row in ranking_rows
            ],
        )

    @app.get(
        "/api/v1/pubs/premises/{premises_id}/notes",
        response_model=PubsPremisesNotesResponse,
    )
    def pubs_premises_notes(
        premises_id: str,
        _auth: Annotated[AuthContext, Depends(require_auth)],
    ) -> PubsPremisesNotesResponse:
        client, dataset = _get_bigquery_dependencies()
        rows = _execute_query(
            client=client,
            query=_pubs_notes_select_query(dataset),
            query_params=[
                bigquery.ScalarQueryParameter("premises_id", "STRING", premises_id),
            ],
        )
        if not rows:
            return PubsPremisesNotesResponse(
                premises_id=premises_id,
                stage=None,
                notes=None,
                tenure=None,
                title_number=None,
                freehold_likelihood=None,
                asking_price_gbp=None,
                broker=None,
                last_title_check_date=None,
                updated_at=None,
                updated_by=None,
            )

        row = rows[0]
        return PubsPremisesNotesResponse(
            premises_id=str(_row_value(row, "premises_id")),
            stage=_to_str(_row_value(row, "stage")),
            notes=_to_str(_row_value(row, "notes")),
            tenure=_to_str(_row_value(row, "tenure")),
            title_number=_to_str(_row_value(row, "title_number")),
            freehold_likelihood=_to_float(_row_value(row, "freehold_likelihood")),
            asking_price_gbp=_to_float(_row_value(row, "asking_price_gbp")),
            broker=_to_str(_row_value(row, "broker")),
            last_title_check_date=_row_value(row, "last_title_check_date"),
            updated_at=_row_value(row, "updated_at"),
            updated_by=_to_str(_row_value(row, "updated_by")),
        )

    @app.post(
        "/api/v1/pubs/premises/{premises_id}/notes",
        response_model=PubsPremisesNotesResponse,
    )
    def upsert_pubs_premises_notes(
        premises_id: str,
        payload: PubsPremisesNotesRequest,
        _auth: Annotated[AuthContext, Depends(require_auth)],
    ) -> PubsPremisesNotesResponse:
        stage = _normalize_notes_stage(payload.stage)
        notes = _to_str(payload.notes)
        tenure = _normalize_notes_tenure(payload.tenure)
        title_number = _to_str(payload.title_number)
        freehold_likelihood = _normalize_zero_to_one(
            payload.freehold_likelihood,
            field_name="freehold_likelihood",
        )
        asking_price_gbp = _to_float(payload.asking_price_gbp)
        broker = _to_str(payload.broker)
        last_title_check_date = payload.last_title_check_date
        updated_by = _to_str(payload.updated_by) or "operator"
        updated_at = datetime.now(timezone.utc)  # noqa: UP017

        client, dataset = _get_bigquery_dependencies()
        _execute_query(
            client=client,
            query=_pubs_notes_upsert_query(dataset),
            query_params=[
                bigquery.ScalarQueryParameter("premises_id", "STRING", premises_id),
                bigquery.ScalarQueryParameter("stage", "STRING", stage),
                bigquery.ScalarQueryParameter("notes", "STRING", notes),
                bigquery.ScalarQueryParameter("tenure", "STRING", tenure),
                bigquery.ScalarQueryParameter("title_number", "STRING", title_number),
                bigquery.ScalarQueryParameter(
                    "freehold_likelihood",
                    "FLOAT64",
                    freehold_likelihood,
                ),
                bigquery.ScalarQueryParameter(
                    "asking_price_gbp",
                    "FLOAT64",
                    asking_price_gbp,
                ),
                bigquery.ScalarQueryParameter("broker", "STRING", broker),
                bigquery.ScalarQueryParameter(
                    "last_title_check_date",
                    "DATE",
                    last_title_check_date,
                ),
                bigquery.ScalarQueryParameter(
                    "updated_at",
                    "TIMESTAMP",
                    updated_at,
                ),
                bigquery.ScalarQueryParameter("updated_by", "STRING", updated_by),
            ],
        )
        return PubsPremisesNotesResponse(
            premises_id=premises_id,
            stage=stage,
            notes=notes,
            tenure=tenure,
            title_number=title_number,
            freehold_likelihood=freehold_likelihood,
            asking_price_gbp=asking_price_gbp,
            broker=broker,
            last_title_check_date=last_title_check_date,
            updated_at=updated_at,
            updated_by=updated_by,
        )

    return app


app = create_app()
