from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Sequence
from uuid import uuid4

from hospo_os.event_log import EventLogEntry, EventLogStore
from hospo_os.storage import BigQueryAdapter
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES

DEFAULT_PROCESSING_SOURCE = "virtual_controller"
TASK_TYPE_CADENCE_MISSING = "invoice.cadence_missing"
EVENT_TYPE_COVERAGE_LOW = "data_quality.invoice_coverage.low"

DEFAULT_LOOKBACK_DAYS = 180
DEFAULT_MIN_GAP_COUNT = 2
DEFAULT_GRACE_DAYS = 2
DEFAULT_COVERAGE_RATIO_THRESHOLD = 0.9

DEFAULT_WEEKLY_GAP_MIN_DAYS = 5
DEFAULT_WEEKLY_GAP_MAX_DAYS = 9
DEFAULT_FORTNIGHTLY_GAP_MIN_DAYS = 10
DEFAULT_FORTNIGHTLY_GAP_MAX_DAYS = 20
DEFAULT_MONTHLY_GAP_MIN_DAYS = 25
DEFAULT_MONTHLY_GAP_MAX_DAYS = 35

DEFAULT_WEEKLY_CADENCE_DAYS = 7
DEFAULT_FORTNIGHTLY_CADENCE_DAYS = 14
DEFAULT_MONTHLY_CADENCE_DAYS = 30


class InvoiceCoverageMonitorError(RuntimeError):
    pass


@dataclass(frozen=True)
class InvoiceCoverageMonitorOutcome:
    status: str
    task_type: str
    event_type: str
    coverage_ratio: float | None
    expected_count: int
    missing_count: int
    event_emitted: bool


class InvoiceCoverageMonitorJob:
    def __init__(
        self,
        *,
        bq: BigQueryAdapter,
        event_store: EventLogStore | None = None,
        lookback_days: int | None = None,
        min_gap_count: int | None = None,
        grace_days: int | None = None,
        coverage_ratio_threshold: float | None = None,
        weekly_gap_min_days: int | None = None,
        weekly_gap_max_days: int | None = None,
        fortnightly_gap_min_days: int | None = None,
        fortnightly_gap_max_days: int | None = None,
        monthly_gap_min_days: int | None = None,
        monthly_gap_max_days: int | None = None,
    ) -> None:
        self._bq = bq
        self._event_store = event_store
        self._lookback_days = lookback_days or DEFAULT_LOOKBACK_DAYS
        self._min_gap_count = min_gap_count or DEFAULT_MIN_GAP_COUNT
        self._grace_days = grace_days or DEFAULT_GRACE_DAYS
        self._coverage_ratio_threshold = (
            coverage_ratio_threshold
            if coverage_ratio_threshold is not None
            else DEFAULT_COVERAGE_RATIO_THRESHOLD
        )
        self._weekly_gap_min_days = weekly_gap_min_days or DEFAULT_WEEKLY_GAP_MIN_DAYS
        self._weekly_gap_max_days = weekly_gap_max_days or DEFAULT_WEEKLY_GAP_MAX_DAYS
        self._fortnightly_gap_min_days = (
            fortnightly_gap_min_days or DEFAULT_FORTNIGHTLY_GAP_MIN_DAYS
        )
        self._fortnightly_gap_max_days = (
            fortnightly_gap_max_days or DEFAULT_FORTNIGHTLY_GAP_MAX_DAYS
        )
        self._monthly_gap_min_days = monthly_gap_min_days or DEFAULT_MONTHLY_GAP_MIN_DAYS
        self._monthly_gap_max_days = monthly_gap_max_days or DEFAULT_MONTHLY_GAP_MAX_DAYS

    def run_daily(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        now: datetime | None = None,
    ) -> InvoiceCoverageMonitorOutcome:
        cleaned_tenant = tenant_id.strip()
        if not cleaned_tenant:
            raise InvoiceCoverageMonitorError("Missing tenant_id")

        timestamp = now or datetime.now(timezone.utc)
        dataset = self._bq.dataset_for_tenant(cleaned_tenant)
        params = {
            "tenant_id": cleaned_tenant,
            "site_id": site_id,
            "now": timestamp,
            "lookback_days": self._lookback_days,
            "min_gap_count": self._min_gap_count,
            "grace_days": self._grace_days,
            "weekly_gap_min_days": self._weekly_gap_min_days,
            "weekly_gap_max_days": self._weekly_gap_max_days,
            "fortnightly_gap_min_days": self._fortnightly_gap_min_days,
            "fortnightly_gap_max_days": self._fortnightly_gap_max_days,
            "monthly_gap_min_days": self._monthly_gap_min_days,
            "monthly_gap_max_days": self._monthly_gap_max_days,
            "weekly_cadence_days": DEFAULT_WEEKLY_CADENCE_DAYS,
            "fortnightly_cadence_days": DEFAULT_FORTNIGHTLY_CADENCE_DAYS,
            "monthly_cadence_days": DEFAULT_MONTHLY_CADENCE_DAYS,
        }
        task_sql = _build_invoice_coverage_task_query(
            dataset=dataset,
            invoice_headers_table=VIRTUAL_CONTROLLER_TABLES["invoice_headers"].name,
            tasks_table=VIRTUAL_CONTROLLER_TABLES["tasks"].name,
            audit_log_table=VIRTUAL_CONTROLLER_TABLES["audit_log"].name,
            bq=self._bq,
        )
        self._bq.query(task_sql, params)

        summary_sql = _build_invoice_coverage_summary_query(
            dataset=dataset,
            invoice_headers_table=VIRTUAL_CONTROLLER_TABLES["invoice_headers"].name,
            bq=self._bq,
        )
        summary_rows = self._bq.query_rows(summary_sql, params)
        summary = summary_rows[0] if summary_rows else {}

        expected_count = _coerce_int(summary.get("expected_count"))
        missing_count = _coerce_int(summary.get("missing_count"))
        coverage_ratio = _coerce_float(summary.get("coverage_ratio"))
        missing_suppliers = _coerce_str_list(summary.get("missing_suppliers"))

        if coverage_ratio is None:
            if expected_count > 0:
                coverage_ratio = max(0.0, 1.0 - (missing_count / expected_count))
            else:
                coverage_ratio = None

        event_emitted = False
        if (
            expected_count > 0
            and coverage_ratio is not None
            and coverage_ratio < self._coverage_ratio_threshold
        ):
            event_emitted = self._emit_coverage_event(
                tenant_id=cleaned_tenant,
                site_id=site_id,
                now=timestamp,
                expected_count=expected_count,
                missing_count=missing_count,
                coverage_ratio=coverage_ratio,
                missing_suppliers=missing_suppliers,
            )

        status = "submitted" if expected_count > 0 else "no_data"
        return InvoiceCoverageMonitorOutcome(
            status=status,
            task_type=TASK_TYPE_CADENCE_MISSING,
            event_type=EVENT_TYPE_COVERAGE_LOW,
            coverage_ratio=coverage_ratio,
            expected_count=expected_count,
            missing_count=missing_count,
            event_emitted=event_emitted,
        )

    def _emit_coverage_event(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        now: datetime,
        expected_count: int,
        missing_count: int,
        coverage_ratio: float,
        missing_suppliers: Sequence[str],
    ) -> bool:
        if not self._event_store:
            return False
        date_key = now.date().isoformat()
        idempotency_key = f"{tenant_id}|{site_id or 'all'}|invoice_coverage|{date_key}"
        event = EventLogEntry(
            event_id=str(uuid4()),
            event_type=EVENT_TYPE_COVERAGE_LOW,
            occurred_at=now,
            received_at=now,
            tenant_id=tenant_id,
            site_id=site_id,
            source_system=DEFAULT_PROCESSING_SOURCE,
            source_record_id=None,
            correlation_id=None,
            idempotency_key=idempotency_key,
            payload={
                "expected_count": expected_count,
                "missing_count": missing_count,
                "coverage_ratio": round(coverage_ratio, 4),
                "coverage_ratio_threshold": self._coverage_ratio_threshold,
                "lookback_days": self._lookback_days,
                "grace_days": self._grace_days,
                "missing_suppliers": list(missing_suppliers),
                "cadence_thresholds_days": {
                    "weekly": [self._weekly_gap_min_days, self._weekly_gap_max_days],
                    "fortnightly": [
                        self._fortnightly_gap_min_days,
                        self._fortnightly_gap_max_days,
                    ],
                    "monthly": [self._monthly_gap_min_days, self._monthly_gap_max_days],
                },
            },
        )
        return self._event_store.record(event)


def _build_invoice_coverage_task_query(
    *,
    dataset: str,
    invoice_headers_table: str,
    tasks_table: str,
    audit_log_table: str,
    bq: BigQueryAdapter,
) -> str:
    headers = bq.qualified_table(dataset, invoice_headers_table)
    tasks = bq.qualified_table(dataset, tasks_table)
    audit_log = bq.qualified_table(dataset, audit_log_table)

    return f"""
WITH base_invoices AS (
  SELECT
    tenant_id,
    supplier_key,
    invoice_date
  FROM {headers}
  WHERE tenant_id = @tenant_id
    AND is_credit_note = FALSE
    AND invoice_date >= DATE_SUB(DATE(@now), INTERVAL @lookback_days DAY)
),
ordered AS (
  SELECT
    tenant_id,
    supplier_key,
    invoice_date,
    LAG(invoice_date) OVER (
      PARTITION BY tenant_id, supplier_key
      ORDER BY invoice_date
    ) AS previous_invoice_date
  FROM base_invoices
),
gaps AS (
  SELECT
    tenant_id,
    supplier_key,
    DATE_DIFF(invoice_date, previous_invoice_date, DAY) AS gap_days
  FROM ordered
  WHERE previous_invoice_date IS NOT NULL
),
gap_stats AS (
  SELECT
    tenant_id,
    supplier_key,
    COUNT(*) AS gap_count,
    AVG(gap_days) AS avg_gap_days,
    APPROX_QUANTILES(gap_days, 2)[OFFSET(1)] AS median_gap_days
  FROM gaps
  GROUP BY tenant_id, supplier_key
),
latest AS (
  SELECT
    tenant_id,
    supplier_key,
    MAX(invoice_date) AS last_invoice_date,
    COUNT(*) AS invoice_count
  FROM base_invoices
  GROUP BY tenant_id, supplier_key
),
cadence AS (
  SELECT
    stats.tenant_id,
    stats.supplier_key,
    stats.gap_count,
    stats.avg_gap_days,
    stats.median_gap_days,
    latest.last_invoice_date,
    latest.invoice_count,
    CASE
      WHEN stats.median_gap_days BETWEEN @weekly_gap_min_days AND @weekly_gap_max_days
        THEN 'weekly'
      WHEN stats.median_gap_days BETWEEN @fortnightly_gap_min_days AND @fortnightly_gap_max_days
        THEN 'fortnightly'
      WHEN stats.median_gap_days BETWEEN @monthly_gap_min_days AND @monthly_gap_max_days
        THEN 'monthly'
      ELSE NULL
    END AS cadence_type
  FROM gap_stats AS stats
  JOIN latest
    ON latest.tenant_id = stats.tenant_id
   AND latest.supplier_key = stats.supplier_key
  WHERE stats.gap_count >= @min_gap_count
),
expected AS (
  SELECT
    tenant_id,
    supplier_key,
    cadence_type,
    gap_count,
    avg_gap_days,
    median_gap_days,
    last_invoice_date,
    invoice_count,
    CASE cadence_type
      WHEN 'weekly' THEN @weekly_cadence_days
      WHEN 'fortnightly' THEN @fortnightly_cadence_days
      WHEN 'monthly' THEN @monthly_cadence_days
      ELSE NULL
    END AS cadence_days
  FROM cadence
  WHERE cadence_type IS NOT NULL
),
missing AS (
  SELECT
    *,
    DATE_ADD(last_invoice_date, INTERVAL cadence_days DAY) AS expected_invoice_date
  FROM expected
  WHERE cadence_days IS NOT NULL
    AND DATE_ADD(last_invoice_date, INTERVAL cadence_days DAY)
      <= DATE_SUB(DATE(@now), INTERVAL @grace_days DAY)
),
task_source AS (
  SELECT
    tenant_id,
    supplier_key,
    cadence_type,
    gap_count,
    avg_gap_days,
    median_gap_days,
    last_invoice_date,
    invoice_count,
    expected_invoice_date
  FROM missing
)
MERGE {tasks} AS target
USING (
  SELECT
    src.tenant_id AS tenant_id,
    CONCAT(
      'task_',
      TO_HEX(
        SHA256(
          TO_BYTES(
            CONCAT(
              src.tenant_id,
              '|',
              src.supplier_key,
              '|',
              CAST(src.expected_invoice_date AS STRING),
              '|',
              '{TASK_TYPE_CADENCE_MISSING}'
            )
          )
        )
      )
    ) AS task_id,
    @site_id AS site_id,
    '{TASK_TYPE_CADENCE_MISSING}' AS task_type,
    CONCAT('Missing expected ', src.cadence_type, ' invoice: ', src.supplier_key) AS title,
    CONCAT(
      'Supplier ', src.supplier_key, ' typically invoices ', src.cadence_type, '. ',
      'Last invoice date ', CAST(src.last_invoice_date AS STRING),
      '; expected around ', CAST(src.expected_invoice_date AS STRING), '. ',
      'Suggested action: request invoice or confirm delivery schedule.'
    ) AS summary,
    'P1' AS severity,
    'open' AS status,
    'GM' AS assigned_role,
    @now AS created_at,
    NULL AS updated_at,
    NULL AS due_at,
    TO_JSON(
      STRUCT(
        [STRUCT('bq_query_hash' AS type, TO_HEX(SHA256(TO_BYTES('invoice_coverage'))) AS uri)]
          AS evidence_links,
        0.0 AS computed_impact_gbp,
        0.68 AS confidence,
        'Request missing invoice from supplier or upload to Hospo OS.' AS recommended_next_step,
        [CONCAT(src.supplier_key, '|', CAST(src.expected_invoice_date AS STRING))]
          AS source_record_ids,
        NULL AS impact_pct_of_sales,
        [CONCAT('cadence_', src.cadence_type)] AS confidence_reason_codes,
        STRUCT(
          CAST(DATE_SUB(DATE(@now), INTERVAL @lookback_days DAY) AS STRING) AS window_start,
          CAST(DATE(@now) AS STRING) AS window_end,
          src.cadence_type AS cadence_type,
          src.median_gap_days AS median_gap_days,
          src.avg_gap_days AS avg_gap_days,
          src.gap_count AS gap_count,
          src.invoice_count AS invoice_count,
          CAST(src.last_invoice_date AS STRING) AS last_invoice_date,
          CAST(src.expected_invoice_date AS STRING) AS expected_invoice_date
        ) AS calculation_snapshot,
        NULL AS approval_required,
        NULL AS approver_roles
      )
    ) AS evidence_bundle_json,
    NULL AS approval_required,
    NULL AS approver_roles
  FROM task_source AS src
) AS source
ON target.tenant_id = source.tenant_id
 AND target.task_id = source.task_id
WHEN NOT MATCHED THEN
  INSERT (
    tenant_id,
    task_id,
    site_id,
    task_type,
    title,
    summary,
    severity,
    status,
    assigned_role,
    created_at,
    updated_at,
    due_at,
    evidence_bundle_json,
    approval_required,
    approver_roles
  )
  VALUES (
    source.tenant_id,
    source.task_id,
    source.site_id,
    source.task_type,
    source.title,
    source.summary,
    source.severity,
    source.status,
    source.assigned_role,
    source.created_at,
    source.updated_at,
    source.due_at,
    source.evidence_bundle_json,
    source.approval_required,
    source.approver_roles
  );
MERGE {audit_log} AS target
USING (
  SELECT
    src.tenant_id AS tenant_id,
    CONCAT(
      'audit_',
      TO_HEX(
        SHA256(
          TO_BYTES(CONCAT(src.tenant_id, '|', src.task_id, '|', 'task.created'))
        )
      )
    ) AS audit_id,
    @now AS occurred_at,
    'system' AS actor_user_id,
    'task.created' AS action_type,
    'task' AS object_type,
    src.task_id AS object_id,
    JSON_QUERY(src.evidence_bundle_json, '$.evidence_links') AS evidence_refs,
    TO_JSON(
      STRUCT(
        'system' AS actor_role,
        src.task_type AS task_type,
        src.assigned_role AS assigned_role,
        src.severity AS severity,
        src.status AS status
      )
    ) AS metadata_json,
    'success' AS status
  FROM task_source AS src
) AS source
ON target.tenant_id = source.tenant_id
 AND target.audit_id = source.audit_id
WHEN NOT MATCHED THEN
  INSERT (
    tenant_id,
    audit_id,
    occurred_at,
    actor_user_id,
    action_type,
    object_type,
    object_id,
    evidence_refs,
    metadata_json,
    status
  )
  VALUES (
    source.tenant_id,
    source.audit_id,
    source.occurred_at,
    source.actor_user_id,
    source.action_type,
    source.object_type,
    source.object_id,
    source.evidence_refs,
    source.metadata_json,
    source.status
  );
"""


def _build_invoice_coverage_summary_query(
    *,
    dataset: str,
    invoice_headers_table: str,
    bq: BigQueryAdapter,
) -> str:
    headers = bq.qualified_table(dataset, invoice_headers_table)

    return f"""
WITH base_invoices AS (
  SELECT
    tenant_id,
    supplier_key,
    invoice_date
  FROM {headers}
  WHERE tenant_id = @tenant_id
    AND is_credit_note = FALSE
    AND invoice_date >= DATE_SUB(DATE(@now), INTERVAL @lookback_days DAY)
),
ordered AS (
  SELECT
    tenant_id,
    supplier_key,
    invoice_date,
    LAG(invoice_date) OVER (
      PARTITION BY tenant_id, supplier_key
      ORDER BY invoice_date
    ) AS previous_invoice_date
  FROM base_invoices
),
gaps AS (
  SELECT
    tenant_id,
    supplier_key,
    DATE_DIFF(invoice_date, previous_invoice_date, DAY) AS gap_days
  FROM ordered
  WHERE previous_invoice_date IS NOT NULL
),
gap_stats AS (
  SELECT
    tenant_id,
    supplier_key,
    COUNT(*) AS gap_count,
    APPROX_QUANTILES(gap_days, 2)[OFFSET(1)] AS median_gap_days
  FROM gaps
  GROUP BY tenant_id, supplier_key
),
latest AS (
  SELECT
    tenant_id,
    supplier_key,
    MAX(invoice_date) AS last_invoice_date
  FROM base_invoices
  GROUP BY tenant_id, supplier_key
),
expected AS (
  SELECT
    stats.tenant_id,
    stats.supplier_key,
    latest.last_invoice_date,
    CASE
      WHEN stats.median_gap_days BETWEEN @weekly_gap_min_days AND @weekly_gap_max_days
        THEN @weekly_cadence_days
      WHEN stats.median_gap_days BETWEEN @fortnightly_gap_min_days AND @fortnightly_gap_max_days
        THEN @fortnightly_cadence_days
      WHEN stats.median_gap_days BETWEEN @monthly_gap_min_days AND @monthly_gap_max_days
        THEN @monthly_cadence_days
      ELSE NULL
    END AS cadence_days
  FROM gap_stats AS stats
  JOIN latest
    ON latest.tenant_id = stats.tenant_id
   AND latest.supplier_key = stats.supplier_key
  WHERE stats.gap_count >= @min_gap_count
),
expected_with_dates AS (
  SELECT
    tenant_id,
    supplier_key,
    last_invoice_date,
    cadence_days,
    DATE_ADD(last_invoice_date, INTERVAL cadence_days DAY) AS expected_invoice_date
  FROM expected
  WHERE cadence_days IS NOT NULL
)
SELECT
  COUNT(*) AS expected_count,
  COUNTIF(
    expected_invoice_date <= DATE_SUB(DATE(@now), INTERVAL @grace_days DAY)
  ) AS missing_count,
  SAFE_DIVIDE(
    COUNT(*) - COUNTIF(
      expected_invoice_date <= DATE_SUB(DATE(@now), INTERVAL @grace_days DAY)
    ),
    COUNT(*)
  ) AS coverage_ratio,
  ARRAY_AGG(
    IF(
      expected_invoice_date <= DATE_SUB(DATE(@now), INTERVAL @grace_days DAY),
      supplier_key,
      NULL
    )
    IGNORE NULLS
    LIMIT 10
  ) AS missing_suppliers
FROM expected_with_dates;
"""


def _coerce_int(value: object) -> int:
    if value is None:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _coerce_float(value: object) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _coerce_str_list(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if item is not None]
    return [str(value)]
