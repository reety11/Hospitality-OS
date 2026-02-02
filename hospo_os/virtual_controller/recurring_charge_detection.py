from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from hospo_os.storage import BigQueryAdapter
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES
from hospo_os.virtual_controller.schemas import EventEnvelope

DEFAULT_PROCESSING_SOURCE = "virtual_controller"
TASK_TYPE_RECURRING_CHARGE = "recurring_charge.new_or_changed"
ALERT_TYPE_OWNER_NOTIFY = "recurring_charge.owner_notify"
DEFAULT_LOOKBACK_DAYS = 180
DEFAULT_SALES_WINDOW_DAYS = 28
DEFAULT_WEEKLY_GAP_MIN_DAYS = 5
DEFAULT_WEEKLY_GAP_MAX_DAYS = 9
DEFAULT_MONTHLY_GAP_MIN_DAYS = 25
DEFAULT_MONTHLY_GAP_MAX_DAYS = 35
DEFAULT_RUN_RATE_DAYS = 30.4


class RecurringChargeDetectionError(RuntimeError):
    pass


@dataclass(frozen=True)
class RecurringChargeDetectionOutcome:
    status: str
    invoice_id: str
    task_type: str
    alert_type: str
    lookback_days: int
    sales_window_days: int


class RecurringChargeDetectionJob:
    def __init__(
        self,
        *,
        bq: BigQueryAdapter,
        lookback_days: int | None = None,
        sales_window_days: int | None = None,
        weekly_gap_min_days: int | None = None,
        weekly_gap_max_days: int | None = None,
        monthly_gap_min_days: int | None = None,
        monthly_gap_max_days: int | None = None,
    ) -> None:
        self._bq = bq
        self._lookback_days = lookback_days or DEFAULT_LOOKBACK_DAYS
        self._sales_window_days = sales_window_days or DEFAULT_SALES_WINDOW_DAYS
        self._weekly_gap_min_days = weekly_gap_min_days or DEFAULT_WEEKLY_GAP_MIN_DAYS
        self._weekly_gap_max_days = weekly_gap_max_days or DEFAULT_WEEKLY_GAP_MAX_DAYS
        self._monthly_gap_min_days = monthly_gap_min_days or DEFAULT_MONTHLY_GAP_MIN_DAYS
        self._monthly_gap_max_days = monthly_gap_max_days or DEFAULT_MONTHLY_GAP_MAX_DAYS

    def detect(
        self,
        *,
        event: EventEnvelope,
        now: datetime | None = None,
    ) -> RecurringChargeDetectionOutcome:
        if event.event_type != "invoice.processed":
            return RecurringChargeDetectionOutcome(
                status="skipped",
                invoice_id="",
                task_type=TASK_TYPE_RECURRING_CHARGE,
                alert_type=ALERT_TYPE_OWNER_NOTIFY,
                lookback_days=self._lookback_days,
                sales_window_days=self._sales_window_days,
            )

        cleaned_tenant = event.tenant_id.strip()
        if not cleaned_tenant:
            raise RecurringChargeDetectionError("Missing tenant_id")

        payload = event.payload or {}
        invoice_id = str(payload.get("invoice_id") or "").strip()
        if not invoice_id:
            raise RecurringChargeDetectionError("Missing invoice_id")

        timestamp = now or datetime.now(timezone.utc)
        dataset = self._bq.dataset_for_tenant(cleaned_tenant)
        sql = _build_recurring_charge_query(
            dataset=dataset,
            invoice_headers_table=VIRTUAL_CONTROLLER_TABLES["invoice_headers"].name,
            invoice_lines_table=VIRTUAL_CONTROLLER_TABLES["invoice_lines"].name,
            sales_daily_table=VIRTUAL_CONTROLLER_TABLES["sales_daily"].name,
            tenant_config_table=VIRTUAL_CONTROLLER_TABLES["tenant_config"].name,
            tasks_table=VIRTUAL_CONTROLLER_TABLES["tasks"].name,
            alerts_table=VIRTUAL_CONTROLLER_TABLES["alerts"].name,
            audit_log_table=VIRTUAL_CONTROLLER_TABLES["audit_log"].name,
            bq=self._bq,
        )
        params = {
            "tenant_id": cleaned_tenant,
            "invoice_id": invoice_id,
            "site_id": event.site_id,
            "now": timestamp,
            "lookback_days": self._lookback_days,
            "sales_window_days": self._sales_window_days,
            "weekly_gap_min_days": self._weekly_gap_min_days,
            "weekly_gap_max_days": self._weekly_gap_max_days,
            "monthly_gap_min_days": self._monthly_gap_min_days,
            "monthly_gap_max_days": self._monthly_gap_max_days,
            "run_rate_days": DEFAULT_RUN_RATE_DAYS,
        }
        self._bq.query(sql, params)

        return RecurringChargeDetectionOutcome(
            status="submitted",
            invoice_id=invoice_id,
            task_type=TASK_TYPE_RECURRING_CHARGE,
            alert_type=ALERT_TYPE_OWNER_NOTIFY,
            lookback_days=self._lookback_days,
            sales_window_days=self._sales_window_days,
        )


def _build_recurring_charge_query(
    *,
    dataset: str,
    invoice_headers_table: str,
    invoice_lines_table: str,
    sales_daily_table: str,
    tenant_config_table: str,
    tasks_table: str,
    alerts_table: str,
    audit_log_table: str,
    bq: BigQueryAdapter,
) -> str:
    headers = bq.qualified_table(dataset, invoice_headers_table)
    lines = bq.qualified_table(dataset, invoice_lines_table)
    sales = bq.qualified_table(dataset, sales_daily_table)
    configs = bq.qualified_table(dataset, tenant_config_table)
    tasks = bq.qualified_table(dataset, tasks_table)
    alerts = bq.qualified_table(dataset, alerts_table)
    audit_log = bq.qualified_table(dataset, audit_log_table)

    return f"""
WITH base_lines AS (
  SELECT
    hdr.tenant_id,
    hdr.invoice_id,
    hdr.supplier_key,
    hdr.invoice_date,
    hdr.evidence_gcs_uri,
    line.line_description,
    line.line_total_gbp
  FROM {headers} AS hdr
  JOIN {lines} AS line
    ON line.tenant_id = hdr.tenant_id
   AND line.invoice_id = hdr.invoice_id
  WHERE hdr.tenant_id = @tenant_id
    AND hdr.invoice_id = @invoice_id
    AND hdr.is_credit_note = FALSE
),
base_keys AS (
  SELECT DISTINCT
    supplier_key,
    TRIM(REGEXP_REPLACE(LOWER(line_description), r'[^a-z0-9]+', ' ')) AS normalized_description
  FROM base_lines
  WHERE line_description IS NOT NULL
    AND line_description != ''
),
history_lines AS (
  SELECT
    hdr.tenant_id,
    hdr.invoice_id,
    hdr.supplier_key,
    hdr.invoice_date,
    hdr.evidence_gcs_uri,
    line.line_description,
    line.line_total_gbp,
    TRIM(REGEXP_REPLACE(LOWER(line.line_description), r'[^a-z0-9]+', ' ')) AS normalized_description
  FROM {headers} AS hdr
  JOIN {lines} AS line
    ON line.tenant_id = hdr.tenant_id
   AND line.invoice_id = hdr.invoice_id
  WHERE hdr.tenant_id = @tenant_id
    AND hdr.is_credit_note = FALSE
    AND hdr.invoice_date >= DATE_SUB(DATE(@now), INTERVAL @lookback_days DAY)
),
filtered_history AS (
  SELECT hist.*
  FROM history_lines AS hist
  JOIN base_keys AS base
    ON base.supplier_key = hist.supplier_key
   AND base.normalized_description = hist.normalized_description
  WHERE hist.normalized_description IS NOT NULL
    AND hist.normalized_description != ''
),
occurrences AS (
  SELECT
    tenant_id,
    supplier_key,
    normalized_description,
    invoice_id,
    invoice_date,
    SUM(line_total_gbp) AS amount_gbp,
    ANY_VALUE(evidence_gcs_uri) AS evidence_gcs_uri
  FROM filtered_history
  GROUP BY tenant_id, supplier_key, normalized_description, invoice_id, invoice_date
),
ordered AS (
  SELECT
    *,
    LAG(invoice_date) OVER (
      PARTITION BY tenant_id, supplier_key, normalized_description
      ORDER BY invoice_date
    ) AS previous_invoice_date
  FROM occurrences
),
intervals AS (
  SELECT
    tenant_id,
    supplier_key,
    normalized_description,
    DATE_DIFF(invoice_date, previous_invoice_date, DAY) AS gap_days
  FROM ordered
  WHERE previous_invoice_date IS NOT NULL
),
interval_stats AS (
  SELECT
    tenant_id,
    supplier_key,
    normalized_description,
    APPROX_QUANTILES(gap_days, 2)[OFFSET(1)] AS median_gap_days,
    AVG(gap_days) AS avg_gap_days
  FROM intervals
  GROUP BY tenant_id, supplier_key, normalized_description
),
occurrence_stats AS (
  SELECT
    tenant_id,
    supplier_key,
    normalized_description,
    COUNT(*) AS occurrence_count,
    MIN(invoice_date) AS first_invoice_date,
    MAX(invoice_date) AS last_invoice_date
  FROM occurrences
  GROUP BY tenant_id, supplier_key, normalized_description
),
ranked AS (
  SELECT
    *,
    ROW_NUMBER() OVER (
      PARTITION BY tenant_id, supplier_key, normalized_description
      ORDER BY invoice_date DESC
    ) AS recency_rank
  FROM occurrences
),
latest AS (
  SELECT * FROM ranked WHERE recency_rank = 1
),
baseline AS (
  SELECT
    tenant_id,
    supplier_key,
    normalized_description,
    AVG(amount_gbp) AS baseline_amount_gbp
  FROM ranked
  WHERE recency_rank > 1
  GROUP BY tenant_id, supplier_key, normalized_description
),
recurrence AS (
  SELECT
    stats.tenant_id AS tenant_id,
    stats.supplier_key AS supplier_key,
    stats.normalized_description AS normalized_description,
    stats.occurrence_count AS occurrence_count,
    stats.first_invoice_date AS first_invoice_date,
    stats.last_invoice_date AS last_invoice_date,
    intervals.median_gap_days AS median_gap_days,
    intervals.avg_gap_days AS avg_gap_days,
    latest.invoice_id AS latest_invoice_id,
    latest.invoice_date AS latest_invoice_date,
    latest.amount_gbp AS latest_amount_gbp,
    latest.evidence_gcs_uri AS latest_evidence_gcs_uri,
    baseline.baseline_amount_gbp AS baseline_amount_gbp,
    CASE
      WHEN intervals.median_gap_days BETWEEN @weekly_gap_min_days AND @weekly_gap_max_days
        THEN 'weekly'
      WHEN intervals.median_gap_days BETWEEN @monthly_gap_min_days AND @monthly_gap_max_days
        THEN 'monthly'
      ELSE NULL
    END AS cadence_type
  FROM occurrence_stats AS stats
  JOIN interval_stats AS intervals
    ON intervals.tenant_id = stats.tenant_id
   AND intervals.supplier_key = stats.supplier_key
   AND intervals.normalized_description = stats.normalized_description
  JOIN latest
    ON latest.tenant_id = stats.tenant_id
   AND latest.supplier_key = stats.supplier_key
   AND latest.normalized_description = stats.normalized_description
  LEFT JOIN baseline
    ON baseline.tenant_id = stats.tenant_id
   AND baseline.supplier_key = stats.supplier_key
   AND baseline.normalized_description = stats.normalized_description
),
recurring_candidates AS (
  SELECT
    recurrence.*,
    SAFE_DIVIDE(recurrence.latest_amount_gbp * @run_rate_days, recurrence.median_gap_days)
      AS run_rate_gbp,
    SAFE_DIVIDE(recurrence.baseline_amount_gbp * @run_rate_days, recurrence.median_gap_days)
      AS baseline_run_rate_gbp
  FROM recurrence
  WHERE recurrence.cadence_type IS NOT NULL
    AND recurrence.occurrence_count >= 3
    AND recurrence.latest_invoice_id = @invoice_id
),
sales_window AS (
  SELECT
    (
      SELECT SUM(net_sales_gbp)
      FROM {sales}
      WHERE tenant_id = @tenant_id
        AND service_date BETWEEN DATE_SUB(DATE(@now), INTERVAL @sales_window_days DAY)
        AND DATE(@now)
        AND (@site_id IS NULL OR site_id = @site_id)
    ) AS sales_window_gbp
),
config AS (
  SELECT
    (
      SELECT CAST(
        JSON_VALUE(config_json, '$.subscription_owner_notify_floor_pct_sales') AS FLOAT64
      )
      FROM {configs}
      WHERE tenant_id = @tenant_id
      ORDER BY effective_from DESC
      LIMIT 1
    ) AS owner_notify_floor_pct_sales
),
impact AS (
  SELECT
    recurring.*,
    sales.sales_window_gbp AS sales_window_gbp,
    config.owner_notify_floor_pct_sales AS owner_notify_floor_pct_sales,
    recurring.run_rate_gbp - recurring.baseline_run_rate_gbp AS change_gbp,
    SAFE_DIVIDE(
      ABS(recurring.run_rate_gbp - recurring.baseline_run_rate_gbp),
      sales.sales_window_gbp
    ) AS impact_pct_of_sales
  FROM recurring_candidates AS recurring
  CROSS JOIN sales_window AS sales
  CROSS JOIN config
),
task_source AS (
  SELECT
    impact.*,
    CONCAT(
      'task_',
      TO_HEX(
        SHA256(
          TO_BYTES(
            CONCAT(
              impact.tenant_id,
              '|',
              impact.latest_invoice_id,
              '|',
              impact.supplier_key,
              '|',
              impact.normalized_description,
              '|',
              '{TASK_TYPE_RECURRING_CHARGE}'
            )
          )
        )
      )
    ) AS task_id
  FROM impact
)
MERGE {tasks} AS target
USING (
  SELECT
    src.tenant_id AS tenant_id,
    src.task_id AS task_id,
    @site_id AS site_id,
    '{TASK_TYPE_RECURRING_CHARGE}' AS task_type,
    CONCAT(
      'Recurring charge: ',
      src.supplier_key,
      ' / ',
      COALESCE(NULLIF(src.normalized_description, ''), 'unknown charge')
    ) AS title,
    CONCAT(
      'Recurring ',
      src.cadence_type,
      ' charge detected for supplier ',
      src.supplier_key,
      ' (',
      COALESCE(NULLIF(src.normalized_description, ''), 'unknown charge'),
      '). Run-rate GBP ',
      FORMAT('%.2f', src.run_rate_gbp),
      ' vs baseline GBP ',
      FORMAT('%.2f', src.baseline_run_rate_gbp),
      ' (change GBP ',
      FORMAT('%.2f', src.change_gbp),
      ').'
    ) AS summary,
    'P1' AS severity,
    'open' AS status,
    'GM' AS assigned_role,
    @now AS created_at,
    NULL AS updated_at,
    NULL AS due_at,
    TO_JSON(
      STRUCT(
        [STRUCT('gcs_uri' AS type, src.latest_evidence_gcs_uri AS uri)] AS evidence_links,
        ABS(src.change_gbp) AS computed_impact_gbp,
        0.76 AS confidence,
        CONCAT(
          'Confirm whether this recurring charge is expected ',
          'and adjust if needed.'
        ) AS recommended_next_step,
        [src.latest_invoice_id] AS source_record_ids,
        src.impact_pct_of_sales AS impact_pct_of_sales,
        [CONCAT('cadence_', src.cadence_type)] AS confidence_reason_codes,
        STRUCT(
          CAST(src.first_invoice_date AS STRING) AS window_start,
          CAST(src.last_invoice_date AS STRING) AS window_end,
          'avg_prior_occurrences' AS baseline_method,
          src.cadence_type AS cadence_type,
          src.median_gap_days AS median_gap_days,
          src.avg_gap_days AS avg_gap_days,
          src.occurrence_count AS occurrence_count,
          src.latest_amount_gbp AS latest_amount_gbp,
          src.baseline_amount_gbp AS baseline_amount_gbp,
          src.run_rate_gbp AS run_rate_gbp,
          src.baseline_run_rate_gbp AS baseline_run_rate_gbp,
          src.change_gbp AS change_gbp,
          src.sales_window_gbp AS sales_window_gbp,
          @sales_window_days AS sales_window_days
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
MERGE {alerts} AS target
USING (
  SELECT
    src.tenant_id AS tenant_id,
    CONCAT(
      'alert_',
      TO_HEX(
        SHA256(
          TO_BYTES(
            CONCAT(src.tenant_id, '|', src.task_id, '|', '{ALERT_TYPE_OWNER_NOTIFY}')
          )
        )
      )
    ) AS alert_id,
    @site_id AS site_id,
    '{ALERT_TYPE_OWNER_NOTIFY}' AS alert_type,
    'P1' AS severity,
    CONCAT(
      'Recurring charge impact above threshold: ',
      src.supplier_key
    ) AS title,
    CONCAT(
      'Run-rate change GBP ',
      FORMAT('%.2f', src.change_gbp),
      ' equals ',
      COALESCE(CAST(ROUND(src.impact_pct_of_sales * 100, 2) AS STRING), 'unknown'),
      '% of sales (threshold ',
      COALESCE(CAST(ROUND(src.owner_notify_floor_pct_sales * 100, 2) AS STRING), 'unknown'),
      '%).'
    ) AS summary,
    @now AS created_at,
    TO_JSON(
      STRUCT(
        [STRUCT('gcs_uri' AS type, src.latest_evidence_gcs_uri AS uri)] AS evidence_links,
        ABS(src.change_gbp) AS computed_impact_gbp,
        0.8 AS confidence,
        CONCAT(
          'Review the recurring charge impact ',
          'and decide if action is needed.'
        ) AS recommended_next_step,
        [src.latest_invoice_id] AS source_record_ids,
        src.impact_pct_of_sales AS impact_pct_of_sales,
        [CONCAT('cadence_', src.cadence_type)] AS confidence_reason_codes,
        STRUCT(
          CAST(src.first_invoice_date AS STRING) AS window_start,
          CAST(src.last_invoice_date AS STRING) AS window_end,
          'avg_prior_occurrences' AS baseline_method,
          src.cadence_type AS cadence_type,
          src.run_rate_gbp AS run_rate_gbp,
          src.baseline_run_rate_gbp AS baseline_run_rate_gbp,
          src.change_gbp AS change_gbp,
          src.sales_window_gbp AS sales_window_gbp,
          @sales_window_days AS sales_window_days
        ) AS calculation_snapshot,
        NULL AS approval_required,
        NULL AS approver_roles
      )
    ) AS evidence_bundle_json,
    src.task_id AS linked_task_id
  FROM task_source AS src
  WHERE src.owner_notify_floor_pct_sales IS NOT NULL
    AND src.impact_pct_of_sales IS NOT NULL
    AND src.impact_pct_of_sales >= src.owner_notify_floor_pct_sales
) AS source
ON target.tenant_id = source.tenant_id
 AND target.alert_id = source.alert_id
WHEN NOT MATCHED THEN
  INSERT (
    tenant_id,
    alert_id,
    site_id,
    alert_type,
    severity,
    title,
    summary,
    created_at,
    evidence_bundle_json,
    linked_task_id
  )
  VALUES (
    source.tenant_id,
    source.alert_id,
    source.site_id,
    source.alert_type,
    source.severity,
    source.title,
    source.summary,
    source.created_at,
    source.evidence_bundle_json,
    source.linked_task_id
  );
"""
