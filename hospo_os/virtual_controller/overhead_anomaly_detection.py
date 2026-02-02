from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from hospo_os.storage import BigQueryAdapter
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES
from hospo_os.virtual_controller.schemas import EventEnvelope

DEFAULT_PROCESSING_SOURCE = "virtual_controller"
TASK_TYPE_OVERHEAD_ANOMALY = "overhead.anomaly"
ALERT_TYPE_OVERHEAD_ANOMALY = "overhead.anomaly"
DEFAULT_BASELINE_WINDOW_DAYS = 56
DEFAULT_VARIANCE_PCT_THRESHOLD = 0.2
DEFAULT_IMPACT_FLOOR_PCT_SALES = 0.003
DEFAULT_COVERAGE_RATIO_THRESHOLD = 0.9
DEFAULT_FIXED_CATEGORY_IDS = (
    "rent",
    "rates",
    "insurance",
    "subscriptions",
    "professional_fees",
    "telecoms",
    "bank_fees",
    "security",
    "equipment",
    "utilities",
    "pest_control",
)


class OverheadAnomalyDetectionError(RuntimeError):
    pass


@dataclass(frozen=True)
class OverheadAnomalyDetectionOutcome:
    status: str
    task_type: str
    alert_type: str
    coverage_ratio_threshold: float


class OverheadAnomalyDetectionJob:
    def __init__(
        self,
        *,
        bq: BigQueryAdapter,
        coverage_ratio_threshold: float | None = None,
    ) -> None:
        self._bq = bq
        self._coverage_ratio_threshold = (
            coverage_ratio_threshold
            if coverage_ratio_threshold is not None
            else DEFAULT_COVERAGE_RATIO_THRESHOLD
        )

    def detect(
        self,
        *,
        event: EventEnvelope,
        now: datetime | None = None,
    ) -> OverheadAnomalyDetectionOutcome:
        if event.event_type != "invoice.processed":
            return OverheadAnomalyDetectionOutcome(
                status="skipped",
                task_type=TASK_TYPE_OVERHEAD_ANOMALY,
                alert_type=ALERT_TYPE_OVERHEAD_ANOMALY,
                coverage_ratio_threshold=self._coverage_ratio_threshold,
            )

        cleaned_tenant = event.tenant_id.strip()
        if not cleaned_tenant:
            raise OverheadAnomalyDetectionError("Missing tenant_id")

        timestamp = now or datetime.now(timezone.utc)
        dataset = self._bq.dataset_for_tenant(cleaned_tenant)
        sql = _build_overhead_anomaly_query(
            dataset=dataset,
            invoice_headers_table=VIRTUAL_CONTROLLER_TABLES["invoice_headers"].name,
            invoice_lines_table=VIRTUAL_CONTROLLER_TABLES["invoice_lines"].name,
            invoice_documents_table=VIRTUAL_CONTROLLER_TABLES["invoice_documents"].name,
            sales_daily_table=VIRTUAL_CONTROLLER_TABLES["sales_daily"].name,
            covers_daily_table=VIRTUAL_CONTROLLER_TABLES["covers_daily"].name,
            tenant_config_table=VIRTUAL_CONTROLLER_TABLES["tenant_config"].name,
            tasks_table=VIRTUAL_CONTROLLER_TABLES["tasks"].name,
            alerts_table=VIRTUAL_CONTROLLER_TABLES["alerts"].name,
            audit_log_table=VIRTUAL_CONTROLLER_TABLES["audit_log"].name,
            bq=self._bq,
        )
        params = {
            "tenant_id": cleaned_tenant,
            "site_id": event.site_id,
            "now": timestamp,
            "coverage_ratio_threshold": self._coverage_ratio_threshold,
        }
        self._bq.query(sql, params)

        return OverheadAnomalyDetectionOutcome(
            status="submitted",
            task_type=TASK_TYPE_OVERHEAD_ANOMALY,
            alert_type=ALERT_TYPE_OVERHEAD_ANOMALY,
            coverage_ratio_threshold=self._coverage_ratio_threshold,
        )


def _build_overhead_anomaly_query(
    *,
    dataset: str,
    invoice_headers_table: str,
    invoice_lines_table: str,
    invoice_documents_table: str,
    sales_daily_table: str,
    covers_daily_table: str,
    tenant_config_table: str,
    tasks_table: str,
    alerts_table: str,
    audit_log_table: str,
    bq: BigQueryAdapter,
) -> str:
    headers = bq.qualified_table(dataset, invoice_headers_table)
    lines = bq.qualified_table(dataset, invoice_lines_table)
    documents = bq.qualified_table(dataset, invoice_documents_table)
    sales = bq.qualified_table(dataset, sales_daily_table)
    covers = bq.qualified_table(dataset, covers_daily_table)
    configs = bq.qualified_table(dataset, tenant_config_table)
    tasks = bq.qualified_table(dataset, tasks_table)
    alerts = bq.qualified_table(dataset, alerts_table)
    audit_log = bq.qualified_table(dataset, audit_log_table)
    fixed_categories = ", ".join(f"'{category}'" for category in DEFAULT_FIXED_CATEGORY_IDS)

    return f"""
WITH config AS (
  SELECT
    COALESCE(
      (
        SELECT CAST(JSON_VALUE(config_json, '$.overhead_thresholds.baseline_window_days') AS INT64)
        FROM {configs}
        WHERE tenant_id = @tenant_id
        ORDER BY effective_from DESC
        LIMIT 1
      ),
      {DEFAULT_BASELINE_WINDOW_DAYS}
    ) AS baseline_window_days,
    COALESCE(
      (
        SELECT CAST(
          JSON_VALUE(config_json, '$.overhead_thresholds.variance_pct_threshold') AS FLOAT64
        )
        FROM {configs}
        WHERE tenant_id = @tenant_id
        ORDER BY effective_from DESC
        LIMIT 1
      ),
      {DEFAULT_VARIANCE_PCT_THRESHOLD}
    ) AS variance_pct_threshold,
    COALESCE(
      (
        SELECT CAST(
          JSON_VALUE(config_json, '$.overhead_thresholds.impact_floor_pct_sales') AS FLOAT64
        )
        FROM {configs}
        WHERE tenant_id = @tenant_id
        ORDER BY effective_from DESC
        LIMIT 1
      ),
      {DEFAULT_IMPACT_FLOOR_PCT_SALES}
    ) AS impact_floor_pct_sales,
    (
      SELECT CAST(
        JSON_VALUE(config_json, '$.overhead_thresholds.impact_floor_gbp') AS FLOAT64
      )
      FROM {configs}
      WHERE tenant_id = @tenant_id
      ORDER BY effective_from DESC
      LIMIT 1
    ) AS impact_floor_gbp,
    COALESCE(
      (
        SELECT LOWER(JSON_VALUE(config_json, '$.overhead_driver'))
        FROM {configs}
        WHERE tenant_id = @tenant_id
        ORDER BY effective_from DESC
        LIMIT 1
      ),
      'covers'
    ) AS overhead_driver,
    (
      SELECT config_json
      FROM {configs}
      WHERE tenant_id = @tenant_id
      ORDER BY effective_from DESC
      LIMIT 1
    ) AS config_json
),
current_periods AS (
  SELECT
    DATE_TRUNC(DATE(@now), WEEK(MONDAY)) AS current_week_start,
    DATE_TRUNC(DATE(@now), MONTH) AS current_month_start
),
line_items AS (
  SELECT
    hdr.tenant_id AS tenant_id,
    hdr.invoice_id AS invoice_id,
    hdr.invoice_date AS invoice_date,
    hdr.is_credit_note AS is_credit_note,
    COALESCE(line.category_id, 'other') AS category_id,
    hdr.evidence_gcs_uri AS evidence_gcs_uri,
    CASE
      WHEN hdr.is_credit_note THEN -CAST(line.line_total_gbp AS FLOAT64)
      ELSE CAST(line.line_total_gbp AS FLOAT64)
    END AS net_line_total_gbp
  FROM {headers} AS hdr
  JOIN {lines} AS line
    ON line.tenant_id = hdr.tenant_id
   AND line.invoice_id = hdr.invoice_id
  WHERE hdr.tenant_id = @tenant_id
    AND hdr.invoice_date IS NOT NULL
),
categorized AS (
  SELECT
    base.*,
    CASE
      WHEN base.raw_driver IN ('covers', 'net_sales', 'fixed') THEN base.raw_driver
      WHEN base.category_id IN ({fixed_categories}) THEN 'fixed'
      ELSE 'covers'
    END AS driver_type
  FROM (
    SELECT
      li.*,
      LOWER(
        COALESCE(
          JSON_VALUE(config.config_json, CONCAT('$.overhead_category_drivers.', li.category_id)),
          config.overhead_driver
        )
      ) AS raw_driver
    FROM line_items AS li
    CROSS JOIN config
  ) AS base
),
period_spend AS (
  SELECT
    tenant_id,
    category_id,
    driver_type,
    CASE WHEN driver_type = 'fixed' THEN 'monthly' ELSE 'weekly' END AS period_type,
    CASE
      WHEN driver_type = 'fixed'
        THEN DATE_TRUNC(invoice_date, MONTH)
      ELSE DATE_TRUNC(invoice_date, WEEK(MONDAY))
    END AS period_start,
    SUM(net_line_total_gbp) AS net_spend_gbp,
    ARRAY_AGG(DISTINCT evidence_gcs_uri IGNORE NULLS) AS evidence_uris,
    COUNT(DISTINCT invoice_id) AS invoice_count
  FROM categorized
  GROUP BY tenant_id, category_id, driver_type, period_type, period_start
),
periods AS (
  SELECT
    period_spend.*,
    CASE
      WHEN period_type = 'weekly'
        THEN DATE_ADD(period_start, INTERVAL 6 DAY)
      ELSE DATE_SUB(DATE_ADD(period_start, INTERVAL 1 MONTH), INTERVAL 1 DAY)
    END AS period_end
  FROM period_spend
),
distinct_periods AS (
  SELECT DISTINCT period_type, period_start, period_end FROM periods
),
sales_by_period AS (
  SELECT
    dp.period_type,
    dp.period_start,
    SUM(sd.net_sales_gbp) AS period_sales_gbp
  FROM distinct_periods AS dp
  LEFT JOIN {sales} AS sd
    ON sd.tenant_id = @tenant_id
   AND (@site_id IS NULL OR sd.site_id = @site_id)
   AND sd.service_date BETWEEN dp.period_start AND dp.period_end
  GROUP BY dp.period_type, dp.period_start
),
covers_by_period AS (
  SELECT
    dp.period_type,
    dp.period_start,
    SUM(cd.covers) AS period_covers
  FROM distinct_periods AS dp
  LEFT JOIN {covers} AS cd
    ON cd.tenant_id = @tenant_id
   AND (@site_id IS NULL OR cd.site_id = @site_id)
   AND cd.service_date BETWEEN dp.period_start AND dp.period_end
  GROUP BY dp.period_type, dp.period_start
),
periods_with_drivers AS (
  SELECT
    p.*,
    sales.period_sales_gbp AS period_sales_gbp,
    covers.period_covers AS period_covers,
    CASE
      WHEN p.driver_type = 'covers'
        AND covers.period_covers IS NOT NULL
        AND covers.period_covers > 0
        THEN CAST(covers.period_covers AS FLOAT64)
      ELSE CAST(sales.period_sales_gbp AS FLOAT64)
    END AS driver_value,
    CASE
      WHEN p.driver_type = 'covers'
        AND (covers.period_covers IS NULL OR covers.period_covers = 0)
        THEN 'fallback_sales'
      WHEN p.driver_type = 'covers'
        THEN 'covers'
      ELSE 'sales'
    END AS driver_source
  FROM periods AS p
  LEFT JOIN sales_by_period AS sales
    ON sales.period_type = p.period_type
   AND sales.period_start = p.period_start
  LEFT JOIN covers_by_period AS covers
    ON covers.period_type = p.period_type
   AND covers.period_start = p.period_start
),
coverage AS (
  SELECT
    SAFE_DIVIDE(
      (
        SELECT COUNT(*)
        FROM {headers} AS hdr
        WHERE hdr.tenant_id = @tenant_id
          AND hdr.invoice_date >= DATE_SUB(
            DATE(@now),
            INTERVAL config.baseline_window_days DAY
          )
      ),
      NULLIF(
        (
          SELECT COUNT(*)
          FROM {documents} AS doc
          WHERE doc.tenant_id = @tenant_id
            AND doc.document_type IN ('invoice', 'credit_note')
            AND DATE(doc.received_at) >= DATE_SUB(
              DATE(@now),
              INTERVAL config.baseline_window_days DAY
            )
        ),
        0
      )
    ) AS coverage_ratio,
    (
      SELECT COUNT(*)
      FROM {documents} AS doc
      WHERE doc.tenant_id = @tenant_id
        AND doc.document_type IN ('invoice', 'credit_note')
        AND DATE(doc.received_at) >= DATE_SUB(
          DATE(@now),
          INTERVAL config.baseline_window_days DAY
        )
    ) AS document_count,
    (
      SELECT COUNT(*)
      FROM {headers} AS hdr
      WHERE hdr.tenant_id = @tenant_id
        AND hdr.invoice_date >= DATE_SUB(
          DATE(@now),
          INTERVAL config.baseline_window_days DAY
        )
    ) AS header_count
  FROM config
),
baseline AS (
  SELECT
    pwd.*,
    config.baseline_window_days AS baseline_window_days,
    config.variance_pct_threshold AS variance_pct_threshold,
    config.impact_floor_pct_sales AS impact_floor_pct_sales,
    config.impact_floor_gbp AS impact_floor_gbp,
    (
      SELECT AVG(prev.net_spend_gbp)
      FROM periods_with_drivers AS prev
      WHERE prev.tenant_id = pwd.tenant_id
        AND prev.category_id = pwd.category_id
        AND prev.period_type = pwd.period_type
        AND prev.period_start < pwd.period_start
        AND prev.period_start >= DATE_SUB(
          pwd.period_start,
          INTERVAL config.baseline_window_days DAY
        )
    ) AS baseline_net_spend_gbp,
    (
      SELECT AVG(SAFE_DIVIDE(prev.net_spend_gbp, prev.driver_value))
      FROM periods_with_drivers AS prev
      WHERE prev.tenant_id = pwd.tenant_id
        AND prev.category_id = pwd.category_id
        AND prev.period_type = pwd.period_type
        AND prev.period_start < pwd.period_start
        AND prev.period_start >= DATE_SUB(
          pwd.period_start,
          INTERVAL config.baseline_window_days DAY
        )
        AND prev.driver_value IS NOT NULL
        AND prev.driver_value != 0
    ) AS baseline_normalized_spend,
    (
      SELECT COUNT(*)
      FROM periods_with_drivers AS prev
      WHERE prev.tenant_id = pwd.tenant_id
        AND prev.category_id = pwd.category_id
        AND prev.period_type = pwd.period_type
        AND prev.period_start < pwd.period_start
        AND prev.period_start >= DATE_SUB(
          pwd.period_start,
          INTERVAL config.baseline_window_days DAY
        )
    ) AS baseline_periods
  FROM periods_with_drivers AS pwd
  CROSS JOIN config
),
scored AS (
  SELECT
    baseline.*,
    SAFE_DIVIDE(
      baseline.net_spend_gbp,
      baseline.driver_value
    ) AS normalized_spend,
    SAFE_DIVIDE(
      SAFE_DIVIDE(
        baseline.net_spend_gbp,
        baseline.driver_value
      ) - baseline.baseline_normalized_spend,
      baseline.baseline_normalized_spend
    ) AS variance_pct,
    baseline.net_spend_gbp - baseline.baseline_net_spend_gbp AS impact_gbp,
    SAFE_DIVIDE(
      ABS(baseline.net_spend_gbp - baseline.baseline_net_spend_gbp),
      baseline.period_sales_gbp
    ) AS impact_pct_sales
  FROM baseline
),
current_period_scored AS (
  SELECT scored.*
  FROM scored
  CROSS JOIN current_periods
  WHERE (
    scored.period_type = 'weekly'
    AND scored.period_start = current_periods.current_week_start
  )
  OR (
    scored.period_type = 'monthly'
    AND scored.period_start = current_periods.current_month_start
  )
),
anomalies AS (
  SELECT
    scored.*,
    coverage.coverage_ratio AS coverage_ratio,
    coverage.document_count AS coverage_document_count,
    coverage.header_count AS coverage_header_count,
    IF(
      coverage.coverage_ratio IS NULL OR coverage.coverage_ratio < @coverage_ratio_threshold,
      TRUE,
      FALSE
    ) AS coverage_incomplete,
    IF(
      ABS(scored.variance_pct) >= scored.variance_pct_threshold
      AND (
        (
          scored.impact_pct_sales IS NOT NULL
          AND scored.impact_pct_sales >= scored.impact_floor_pct_sales
        )
        OR (
          scored.impact_floor_gbp IS NOT NULL
          AND ABS(scored.impact_gbp) >= scored.impact_floor_gbp
        )
      ),
      TRUE,
      FALSE
    ) AS is_material
  FROM current_period_scored AS scored
  CROSS JOIN coverage
),
task_source AS (
  SELECT
    anomaly.*,
    CONCAT(
      'task_',
      TO_HEX(
        SHA256(
          TO_BYTES(
            CONCAT(
              anomaly.tenant_id,
              '|',
              COALESCE(@site_id, 'all'),
              '|',
              anomaly.category_id,
              '|',
              CAST(anomaly.period_start AS STRING),
              '|',
              anomaly.period_type,
              '|',
              '{TASK_TYPE_OVERHEAD_ANOMALY}'
            )
          )
        )
      )
    ) AS task_id,
    CONCAT(
      'bqhash_overhead_',
      TO_HEX(
        SHA256(
          TO_BYTES(
            CONCAT(
              anomaly.tenant_id,
              '|',
              anomaly.category_id,
              '|',
              CAST(anomaly.period_start AS STRING),
              '|',
              anomaly.period_type
            )
          )
        )
      )
    ) AS evidence_hash,
    CASE
      WHEN anomaly.coverage_incomplete THEN 0.55
      WHEN anomaly.driver_source = 'fallback_sales' THEN 0.65
      ELSE 0.8
    END AS confidence_score
  FROM anomalies AS anomaly
  WHERE anomaly.is_material = TRUE
    AND anomaly.driver_value IS NOT NULL
    AND anomaly.driver_value != 0
    AND anomaly.baseline_normalized_spend IS NOT NULL
)
MERGE {tasks} AS target
USING (
  SELECT
    src.tenant_id AS tenant_id,
    src.task_id AS task_id,
    @site_id AS site_id,
    '{TASK_TYPE_OVERHEAD_ANOMALY}' AS task_type,
    CONCAT(
      CASE WHEN src.period_type = 'monthly' THEN 'Monthly' ELSE 'Weekly' END,
      ' overhead anomaly: ',
      src.category_id
    ) AS title,
    CONCAT(
      CASE WHEN src.period_type = 'monthly' THEN 'Monthly' ELSE 'Weekly' END,
      ' ',
      src.category_id,
      ' spend ',
      CASE WHEN src.variance_pct >= 0 THEN 'up ' ELSE 'down ' END,
      COALESCE(CAST(ROUND(ABS(src.variance_pct) * 100, 1) AS STRING), 'unknown'),
      '% vs baseline. Net GBP ',
      FORMAT('%.2f', src.net_spend_gbp),
      ' (baseline GBP ',
      FORMAT('%.2f', src.baseline_net_spend_gbp),
      ', impact GBP ',
      FORMAT('%.2f', src.impact_gbp),
      '). Driver ',
      src.driver_type,
      ', ',
      CASE
        WHEN src.driver_source = 'fallback_sales' THEN 'sales fallback'
        ELSE src.driver_source
      END,
      '.'
    ) AS summary,
    'P2' AS severity,
    'open' AS status,
    'GM' AS assigned_role,
    @now AS created_at,
    @now AS updated_at,
    NULL AS due_at,
    TO_JSON(
      STRUCT(
        ARRAY_CONCAT(
          [STRUCT('bq_query_hash' AS type, src.evidence_hash AS uri)],
          ARRAY(
            SELECT AS STRUCT 'gcs_uri' AS type, uri AS uri
            FROM UNNEST(IFNULL(src.evidence_uris, [])) AS uri
          )
        ) AS evidence_links,
        ABS(src.impact_gbp) AS computed_impact_gbp,
        src.confidence_score AS confidence,
        CONCAT(
          'Review ',
          src.category_id,
          ' invoices for the period and confirm if spend shift is expected.'
        ) AS recommended_next_step,
        NULL AS source_record_ids,
        src.impact_pct_sales AS impact_pct_of_sales,
        ARRAY_CONCAT(
          IF(src.coverage_incomplete, ['invoice_coverage_incomplete'], []),
          IF(
            src.driver_type = 'covers' AND src.driver_source = 'fallback_sales',
            ['covers_missing_fallback_sales'],
            []
          ),
          [CONCAT('period_', src.period_type)]
        ) AS confidence_reason_codes,
        STRUCT(
          CAST(src.period_start AS STRING) AS window_start,
          CAST(src.period_end AS STRING) AS window_end,
          'trailing_avg' AS baseline_method,
          src.period_type AS period_type,
          src.driver_type AS driver_type,
          src.driver_source AS driver_source,
          src.driver_value AS driver_value,
          src.period_sales_gbp AS period_sales_gbp,
          src.period_covers AS period_covers,
          src.net_spend_gbp AS net_spend_gbp,
          src.normalized_spend AS normalized_spend,
          src.baseline_normalized_spend AS baseline_normalized_spend,
          src.baseline_net_spend_gbp AS baseline_net_spend_gbp,
          src.variance_pct AS variance_pct,
          src.impact_gbp AS impact_gbp,
          src.impact_pct_sales AS impact_pct_sales,
          src.baseline_window_days AS baseline_window_days,
          src.baseline_periods AS baseline_periods,
          src.coverage_ratio AS coverage_ratio,
          src.coverage_document_count AS coverage_document_count,
          src.coverage_header_count AS coverage_header_count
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
WHEN MATCHED THEN
  UPDATE SET
    title = source.title,
    summary = source.summary,
    severity = source.severity,
    updated_at = source.updated_at,
    evidence_bundle_json = source.evidence_bundle_json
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
            CONCAT(src.tenant_id, '|', src.task_id, '|', '{ALERT_TYPE_OVERHEAD_ANOMALY}')
          )
        )
      )
    ) AS alert_id,
    @site_id AS site_id,
    '{ALERT_TYPE_OVERHEAD_ANOMALY}' AS alert_type,
    src.severity AS severity,
    src.title AS title,
    src.summary AS summary,
    @now AS created_at,
    src.evidence_bundle_json AS evidence_bundle_json,
    src.task_id AS linked_task_id
  FROM (
    SELECT
      src.tenant_id,
      src.task_id,
      CONCAT(
        CASE WHEN src.period_type = 'monthly' THEN 'Monthly' ELSE 'Weekly' END,
        ' overhead anomaly: ',
        src.category_id
      ) AS title,
      CONCAT(
        CASE WHEN src.period_type = 'monthly' THEN 'Monthly' ELSE 'Weekly' END,
        ' ',
        src.category_id,
        ' spend ',
        CASE WHEN src.variance_pct >= 0 THEN 'up ' ELSE 'down ' END,
        COALESCE(CAST(ROUND(ABS(src.variance_pct) * 100, 1) AS STRING), 'unknown'),
        '% vs baseline; impact GBP ',
        FORMAT('%.2f', src.impact_gbp),
        ' (',
        COALESCE(CAST(ROUND(src.impact_pct_sales * 100, 2) AS STRING), 'n/a'),
        '% of sales).'
      ) AS summary,
      'P2' AS severity,
      TO_JSON(
        STRUCT(
          ARRAY_CONCAT(
            [STRUCT('bq_query_hash' AS type, src.evidence_hash AS uri)],
            ARRAY(
              SELECT AS STRUCT 'gcs_uri' AS type, uri AS uri
              FROM UNNEST(IFNULL(src.evidence_uris, [])) AS uri
            )
          ) AS evidence_links,
          ABS(src.impact_gbp) AS computed_impact_gbp,
          src.confidence_score AS confidence,
          CONCAT(
            'Check ',
            src.category_id,
            ' spend drivers and confirm any unusual invoices.'
          ) AS recommended_next_step,
          NULL AS source_record_ids,
          src.impact_pct_sales AS impact_pct_of_sales,
          ARRAY_CONCAT(
            IF(src.coverage_incomplete, ['invoice_coverage_incomplete'], []),
            IF(
              src.driver_type = 'covers' AND src.driver_source = 'fallback_sales',
              ['covers_missing_fallback_sales'],
              []
            ),
            [CONCAT('period_', src.period_type)]
          ) AS confidence_reason_codes,
          STRUCT(
            CAST(src.period_start AS STRING) AS window_start,
            CAST(src.period_end AS STRING) AS window_end,
            'trailing_avg' AS baseline_method,
            src.period_type AS period_type,
            src.driver_type AS driver_type,
            src.driver_source AS driver_source,
            src.driver_value AS driver_value,
            src.period_sales_gbp AS period_sales_gbp,
            src.period_covers AS period_covers,
            src.net_spend_gbp AS net_spend_gbp,
            src.normalized_spend AS normalized_spend,
            src.baseline_normalized_spend AS baseline_normalized_spend,
            src.baseline_net_spend_gbp AS baseline_net_spend_gbp,
            src.variance_pct AS variance_pct,
            src.impact_gbp AS impact_gbp,
            src.impact_pct_sales AS impact_pct_sales,
            src.baseline_window_days AS baseline_window_days,
            src.baseline_periods AS baseline_periods,
            src.coverage_ratio AS coverage_ratio,
            src.coverage_document_count AS coverage_document_count,
            src.coverage_header_count AS coverage_header_count
          ) AS calculation_snapshot,
          NULL AS approval_required,
          NULL AS approver_roles
        )
      ) AS evidence_bundle_json
    FROM task_source AS src
  ) AS src
) AS source
ON target.tenant_id = source.tenant_id
 AND target.alert_id = source.alert_id
WHEN MATCHED THEN
  UPDATE SET
    title = source.title,
    summary = source.summary,
    severity = source.severity,
    created_at = source.created_at,
    evidence_bundle_json = source.evidence_bundle_json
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
