from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable

from hospo_os.storage import BigQueryAdapter
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES

DEFAULT_PROCESSING_SOURCE = "virtual_controller"
TASK_TYPE_VAT_DEADLINE_RISK = "vat.deadline.risk"
TASK_TYPE_CASHFLOW_BUFFER_RISK = "cashflow.buffer.risk"
ALERT_TYPE_VAT_DEADLINE_RISK = "vat.deadline.risk"
ALERT_TYPE_CASHFLOW_BUFFER_RISK = "cashflow.buffer.risk"

DEFAULT_REMINDER_OFFSETS_DAYS = (21, 7, 2)
DEFAULT_BUFFER_RISK_WINDOW_DAYS = 7
DEFAULT_NEAR_DUE_DAYS = 2
DEFAULT_WEEKLY_SALES_WINDOW_DAYS = 7
DEFAULT_MONTHLY_SALES_WINDOW_DAYS = 30


class VatRemindersError(RuntimeError):
    pass


@dataclass(frozen=True)
class VatRemindersOutcome:
    status: str
    task_type: str
    buffer_task_type: str
    alert_type: str
    reminder_offsets: tuple[int, ...]
    buffer_risk_window_days: int


class VatRemindersJob:
    def __init__(
        self,
        *,
        bq: BigQueryAdapter,
        reminder_offsets_days: Iterable[int] | None = None,
        buffer_risk_window_days: int | None = None,
        near_due_days: int | None = None,
        weekly_sales_window_days: int | None = None,
        monthly_sales_window_days: int | None = None,
    ) -> None:
        self._bq = bq
        self._reminder_offsets_days = tuple(reminder_offsets_days or DEFAULT_REMINDER_OFFSETS_DAYS)
        self._buffer_risk_window_days = (
            buffer_risk_window_days
            if buffer_risk_window_days is not None
            else DEFAULT_BUFFER_RISK_WINDOW_DAYS
        )
        self._near_due_days = near_due_days if near_due_days is not None else DEFAULT_NEAR_DUE_DAYS
        self._weekly_sales_window_days = (
            weekly_sales_window_days
            if weekly_sales_window_days is not None
            else DEFAULT_WEEKLY_SALES_WINDOW_DAYS
        )
        self._monthly_sales_window_days = (
            monthly_sales_window_days
            if monthly_sales_window_days is not None
            else DEFAULT_MONTHLY_SALES_WINDOW_DAYS
        )

    def run_daily(
        self,
        *,
        tenant_id: str,
        site_id: str | None = None,
        now: datetime | None = None,
    ) -> VatRemindersOutcome:
        cleaned_tenant = tenant_id.strip()
        if not cleaned_tenant:
            raise VatRemindersError("Missing tenant_id")

        timestamp = now or datetime.now(timezone.utc)
        dataset = self._bq.dataset_for_tenant(cleaned_tenant)
        sql = _build_vat_reminders_query(
            dataset=dataset,
            vat_periods_table=VIRTUAL_CONTROLLER_TABLES["vat_periods"].name,
            vat_snapshots_table=VIRTUAL_CONTROLLER_TABLES["vat_snapshots"].name,
            bank_balance_snapshots_table=VIRTUAL_CONTROLLER_TABLES["bank_balance_snapshots"].name,
            sales_daily_table=VIRTUAL_CONTROLLER_TABLES["sales_daily"].name,
            tenant_config_table=VIRTUAL_CONTROLLER_TABLES["tenant_config"].name,
            tasks_table=VIRTUAL_CONTROLLER_TABLES["tasks"].name,
            alerts_table=VIRTUAL_CONTROLLER_TABLES["alerts"].name,
            audit_log_table=VIRTUAL_CONTROLLER_TABLES["audit_log"].name,
            bq=self._bq,
        )
        params = {
            "tenant_id": cleaned_tenant,
            "site_id": site_id,
            "now": timestamp,
            "default_reminder_offsets": [str(offset) for offset in self._reminder_offsets_days],
            "buffer_risk_window_days": self._buffer_risk_window_days,
            "near_due_days": self._near_due_days,
            "weekly_sales_window_days": self._weekly_sales_window_days,
            "monthly_sales_window_days": self._monthly_sales_window_days,
        }
        self._bq.query(sql, params)

        return VatRemindersOutcome(
            status="submitted",
            task_type=TASK_TYPE_VAT_DEADLINE_RISK,
            buffer_task_type=TASK_TYPE_CASHFLOW_BUFFER_RISK,
            alert_type=ALERT_TYPE_CASHFLOW_BUFFER_RISK,
            reminder_offsets=self._reminder_offsets_days,
            buffer_risk_window_days=self._buffer_risk_window_days,
        )


def _build_vat_reminders_query(
    *,
    dataset: str,
    vat_periods_table: str,
    vat_snapshots_table: str,
    bank_balance_snapshots_table: str,
    sales_daily_table: str,
    tenant_config_table: str,
    tasks_table: str,
    alerts_table: str,
    audit_log_table: str,
    bq: BigQueryAdapter,
) -> str:
    vat_periods = bq.qualified_table(dataset, vat_periods_table)
    vat_snapshots = bq.qualified_table(dataset, vat_snapshots_table)
    bank_balances = bq.qualified_table(dataset, bank_balance_snapshots_table)
    sales_daily = bq.qualified_table(dataset, sales_daily_table)
    tenant_config = bq.qualified_table(dataset, tenant_config_table)
    tasks = bq.qualified_table(dataset, tasks_table)
    alerts = bq.qualified_table(dataset, alerts_table)
    audit_log = bq.qualified_table(dataset, audit_log_table)

    return f"""
WITH config AS (
  SELECT
    (
      SELECT JSON_VALUE(config_json, '$.vat.scheme')
      FROM {tenant_config}
      WHERE tenant_id = @tenant_id
      ORDER BY effective_from DESC
      LIMIT 1
    ) AS vat_scheme,
    (
      SELECT JSON_VALUE_ARRAY(config_json, '$.vat.reminder_offsets_days')
      FROM {tenant_config}
      WHERE tenant_id = @tenant_id
      ORDER BY effective_from DESC
      LIMIT 1
    ) AS reminder_offsets_raw,
    (
      SELECT JSON_VALUE(config_json, '$.cash_buffer_rule.mode')
      FROM {tenant_config}
      WHERE tenant_id = @tenant_id
      ORDER BY effective_from DESC
      LIMIT 1
    ) AS buffer_mode,
    (
      SELECT CAST(JSON_VALUE(config_json, '$.cash_buffer_rule.value') AS FLOAT64)
      FROM {tenant_config}
      WHERE tenant_id = @tenant_id
      ORDER BY effective_from DESC
      LIMIT 1
    ) AS buffer_value
),
reminder_offsets AS (
  SELECT
    ARRAY(
      SELECT CAST(offset AS INT64)
      FROM UNNEST(COALESCE(config.reminder_offsets_raw, @default_reminder_offsets)) AS offset
      WHERE SAFE_CAST(offset AS INT64) IS NOT NULL
    ) AS reminder_offsets,
    config.vat_scheme AS vat_scheme,
    config.buffer_mode AS buffer_mode,
    config.buffer_value AS buffer_value
  FROM config
),
vat_period AS (
  SELECT
    tenant_id,
    vat_period_id,
    period_start,
    period_end,
    due_date,
    scheme,
    status
  FROM {vat_periods}
  WHERE tenant_id = @tenant_id
    AND due_date IS NOT NULL
    AND due_date >= DATE(@now)
  ORDER BY due_date
  LIMIT 1
),
vat_snapshot AS (
  SELECT
    snap.tenant_id,
    snap.vat_period_id,
    snap.snapshot_source,
    snap.as_of,
    snap.net_vat_position_gbp,
    snap.evidence_link
  FROM {vat_snapshots} AS snap
  JOIN vat_period AS vp
    ON vp.tenant_id = snap.tenant_id
   AND vp.vat_period_id = snap.vat_period_id
  QUALIFY ROW_NUMBER() OVER (ORDER BY snap.as_of DESC) = 1
),
balance_ranked AS (
  SELECT
    tenant_id,
    account_id,
    balance_gbp,
    as_of
  FROM {bank_balances}
  WHERE tenant_id = @tenant_id
    AND source_system = 'xero'
  QUALIFY ROW_NUMBER() OVER (PARTITION BY account_id ORDER BY as_of DESC) = 1
),
balance_total AS (
  SELECT
    SUM(balance_gbp) AS total_balance_gbp,
    MAX(as_of) AS balance_as_of,
    COUNT(*) AS account_count
  FROM balance_ranked
),
sales_weekly AS (
  SELECT
    SUM(net_sales_gbp) AS weekly_sales_gbp
  FROM {sales_daily}
  WHERE tenant_id = @tenant_id
    AND service_date >= DATE_SUB(DATE(@now), INTERVAL @weekly_sales_window_days DAY)
),
sales_monthly AS (
  SELECT
    SUM(net_sales_gbp) AS monthly_sales_gbp
  FROM {sales_daily}
  WHERE tenant_id = @tenant_id
    AND service_date >= DATE_SUB(DATE(@now), INTERVAL @monthly_sales_window_days DAY)
),
buffer_rule AS (
  SELECT
    reminder_offsets.buffer_mode AS buffer_mode,
    reminder_offsets.buffer_value AS buffer_value,
    CASE
      WHEN reminder_offsets.buffer_mode = 'fixed_gbp' THEN reminder_offsets.buffer_value
      WHEN reminder_offsets.buffer_mode = 'pct_weekly_sales'
        THEN reminder_offsets.buffer_value * COALESCE(sales_weekly.weekly_sales_gbp, 0)
      WHEN reminder_offsets.buffer_mode = 'pct_monthly_sales'
        THEN reminder_offsets.buffer_value * COALESCE(sales_monthly.monthly_sales_gbp, 0)
      ELSE NULL
    END AS buffer_target_gbp,
    COALESCE(sales_weekly.weekly_sales_gbp, 0) AS weekly_sales_gbp,
    COALESCE(sales_monthly.monthly_sales_gbp, 0) AS monthly_sales_gbp
  FROM reminder_offsets
  CROSS JOIN sales_weekly
  CROSS JOIN sales_monthly
),
context AS (
  SELECT
    vp.tenant_id AS tenant_id,
    vp.vat_period_id AS vat_period_id,
    vp.period_start AS period_start,
    vp.period_end AS period_end,
    vp.due_date AS due_date,
    DATE_DIFF(vp.due_date, DATE(@now), DAY) AS days_to_due,
    reminder_offsets.reminder_offsets AS reminder_offsets,
    reminder_offsets.vat_scheme AS vat_scheme,
    vs.snapshot_source AS vat_snapshot_source,
    vs.as_of AS vat_snapshot_as_of,
    vs.net_vat_position_gbp AS net_vat_position_gbp,
    vs.evidence_link AS vat_evidence_link,
    balance_total.total_balance_gbp AS total_balance_gbp,
    balance_total.balance_as_of AS balance_as_of,
    buffer_rule.buffer_mode AS buffer_mode,
    buffer_rule.buffer_value AS buffer_value,
    buffer_rule.buffer_target_gbp AS buffer_target_gbp,
    buffer_rule.weekly_sales_gbp AS weekly_sales_gbp,
    buffer_rule.monthly_sales_gbp AS monthly_sales_gbp,
    GREATEST(COALESCE(vs.net_vat_position_gbp, 0), 0) AS vat_due_gbp,
    CASE
      WHEN balance_total.total_balance_gbp IS NULL OR buffer_rule.buffer_target_gbp IS NULL
        THEN NULL
      ELSE balance_total.total_balance_gbp - GREATEST(COALESCE(vs.net_vat_position_gbp, 0), 0)
    END AS projected_balance_gbp
  FROM vat_period AS vp
  CROSS JOIN reminder_offsets
  LEFT JOIN vat_snapshot AS vs
    ON vs.tenant_id = vp.tenant_id
   AND vs.vat_period_id = vp.vat_period_id
  CROSS JOIN balance_total
  CROSS JOIN buffer_rule
),
vat_reminders AS (
  SELECT
    ctx.*,
    CASE
      WHEN ctx.days_to_due <= @near_due_days THEN 'P1'
      WHEN ctx.days_to_due <= 7 THEN 'P1'
      ELSE 'P2'
    END AS severity
  FROM context AS ctx
  WHERE ctx.days_to_due IS NOT NULL
    AND ctx.days_to_due >= 0
    AND ctx.days_to_due IN UNNEST(ctx.reminder_offsets)
),
buffer_risks AS (
  SELECT
    ctx.*,
    CASE
      WHEN ctx.projected_balance_gbp IS NULL OR ctx.buffer_target_gbp IS NULL THEN NULL
      WHEN ctx.projected_balance_gbp < ctx.buffer_target_gbp THEN TRUE
      ELSE FALSE
    END AS buffer_risk,
    CASE
      WHEN ctx.projected_balance_gbp IS NULL OR ctx.buffer_target_gbp IS NULL
        THEN NULL
      ELSE ctx.buffer_target_gbp - ctx.projected_balance_gbp
    END AS buffer_gap_gbp,
    CASE
      WHEN ctx.days_to_due <= @near_due_days THEN 'P0'
      ELSE 'P1'
    END AS severity
  FROM context AS ctx
  WHERE ctx.days_to_due IS NOT NULL
    AND ctx.days_to_due >= 0
    AND ctx.days_to_due <= @buffer_risk_window_days
    AND ctx.vat_snapshot_as_of IS NOT NULL
)
MERGE {tasks} AS target
USING (
  SELECT
    vat.tenant_id AS tenant_id,
    CONCAT(
      'task_',
      TO_HEX(
        SHA256(
          TO_BYTES(
            CONCAT(
              vat.tenant_id,
              '|',
              vat.vat_period_id,
              '|',
              CAST(vat.due_date AS STRING),
              '|',
              CAST(vat.days_to_due AS STRING),
              '|',
              '{TASK_TYPE_VAT_DEADLINE_RISK}'
            )
          )
        )
      )
    ) AS task_id,
    @site_id AS site_id,
    '{TASK_TYPE_VAT_DEADLINE_RISK}' AS task_type,
    CONCAT('VAT due in ', CAST(vat.days_to_due AS STRING), ' days') AS title,
    CONCAT(
      'VAT due date ', CAST(vat.due_date AS STRING),
      ' (', CAST(vat.days_to_due AS STRING), ' days). ',
      'Estimated net VAT position GBP ',
      COALESCE(FORMAT('%.2f', vat.net_vat_position_gbp), 'unknown'),
      '. ',
      IF(vat.vat_scheme IS NULL, 'Advisory only; scheme not configured. ', ''),
      'No filing or payment is initiated by Hospo OS.'
    ) AS summary,
    vat.severity AS severity,
    'open' AS status,
    'Owner' AS assigned_role,
    @now AS created_at,
    NULL AS updated_at,
    TIMESTAMP(vat.due_date) AS due_at,
    TO_JSON(
      STRUCT(
        ARRAY_CONCAT(
          [STRUCT('bq_query_hash' AS type, TO_HEX(SHA256(TO_BYTES('vat_reminders'))) AS uri)],
          ARRAY(
            SELECT AS STRUCT 'gcs_uri' AS type, uri AS uri
            FROM UNNEST([vat.vat_evidence_link]) AS uri
            WHERE uri IS NOT NULL
          )
        ) AS evidence_links,
        COALESCE(vat.vat_due_gbp, 0) AS computed_impact_gbp,
        0.72 AS confidence,
        'Review VAT figures and check with accountant before any filing or payment.'
          AS recommended_next_step,
        [vat.vat_period_id] AS source_record_ids,
        NULL AS impact_pct_of_sales,
        [
          CONCAT('days_to_due_', CAST(vat.days_to_due AS STRING))
        ] AS confidence_reason_codes,
        STRUCT(
          CAST(vat.period_start AS STRING) AS window_start,
          CAST(vat.period_end AS STRING) AS window_end,
          CAST(vat.due_date AS STRING) AS due_date,
          vat.days_to_due AS days_to_due,
          vat.vat_snapshot_source AS vat_snapshot_source,
          CAST(vat.vat_snapshot_as_of AS STRING) AS vat_snapshot_as_of,
          vat.net_vat_position_gbp AS net_vat_position_gbp,
          vat.vat_due_gbp AS vat_due_gbp,
          vat.reminder_offsets AS reminder_offsets
        ) AS calculation_snapshot,
        NULL AS approval_required,
        NULL AS approver_roles
      )
    ) AS evidence_bundle_json,
    NULL AS approval_required,
    NULL AS approver_roles
  FROM vat_reminders AS vat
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
  FROM (
    SELECT
      vat.tenant_id AS tenant_id,
      CONCAT(
        'task_',
        TO_HEX(
          SHA256(
            TO_BYTES(
              CONCAT(
                vat.tenant_id,
                '|',
                vat.vat_period_id,
                '|',
                CAST(vat.due_date AS STRING),
                '|',
                CAST(vat.days_to_due AS STRING),
                '|',
                '{TASK_TYPE_VAT_DEADLINE_RISK}'
              )
            )
          )
        )
      ) AS task_id,
      @site_id AS site_id,
      '{TASK_TYPE_VAT_DEADLINE_RISK}' AS task_type,
      CONCAT('VAT due in ', CAST(vat.days_to_due AS STRING), ' days') AS title,
      CONCAT(
        'VAT due date ', CAST(vat.due_date AS STRING),
        ' (', CAST(vat.days_to_due AS STRING), ' days). ',
        'Estimated net VAT position GBP ',
        COALESCE(FORMAT('%.2f', vat.net_vat_position_gbp), 'unknown'),
        '. ',
        IF(vat.vat_scheme IS NULL, 'Advisory only; scheme not configured. ', ''),
        'No filing or payment is initiated by Hospo OS.'
      ) AS summary,
      vat.severity AS severity,
      'open' AS status,
      'Owner' AS assigned_role,
      @now AS created_at,
      NULL AS updated_at,
      TIMESTAMP(vat.due_date) AS due_at,
      TO_JSON(
        STRUCT(
          ARRAY_CONCAT(
            [STRUCT('bq_query_hash' AS type, TO_HEX(SHA256(TO_BYTES('vat_reminders'))) AS uri)],
            ARRAY(
              SELECT AS STRUCT 'gcs_uri' AS type, uri AS uri
              FROM UNNEST([vat.vat_evidence_link]) AS uri
              WHERE uri IS NOT NULL
            )
          ) AS evidence_links,
          COALESCE(vat.vat_due_gbp, 0) AS computed_impact_gbp,
          0.72 AS confidence,
          'Review VAT figures and check with accountant before any filing or payment.'
            AS recommended_next_step,
          [vat.vat_period_id] AS source_record_ids,
          NULL AS impact_pct_of_sales,
          [
            CONCAT('days_to_due_', CAST(vat.days_to_due AS STRING))
          ] AS confidence_reason_codes,
          STRUCT(
            CAST(vat.period_start AS STRING) AS window_start,
            CAST(vat.period_end AS STRING) AS window_end,
            CAST(vat.due_date AS STRING) AS due_date,
            vat.days_to_due AS days_to_due,
            vat.vat_snapshot_source AS vat_snapshot_source,
            CAST(vat.vat_snapshot_as_of AS STRING) AS vat_snapshot_as_of,
            vat.net_vat_position_gbp AS net_vat_position_gbp,
            vat.vat_due_gbp AS vat_due_gbp,
            vat.reminder_offsets AS reminder_offsets
          ) AS calculation_snapshot,
          NULL AS approval_required,
          NULL AS approver_roles
        )
      ) AS evidence_bundle_json,
      NULL AS approval_required,
      NULL AS approver_roles
    FROM vat_reminders AS vat
  ) AS src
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
    vat.tenant_id AS tenant_id,
    CONCAT(
      'alert_',
      TO_HEX(
        SHA256(
          TO_BYTES(
            CONCAT(
              vat.tenant_id,
              '|',
              vat.vat_period_id,
              '|',
              CAST(vat.due_date AS STRING),
              '|',
              CAST(vat.days_to_due AS STRING),
              '|',
              '{ALERT_TYPE_VAT_DEADLINE_RISK}'
            )
          )
        )
      )
    ) AS alert_id,
    @site_id AS site_id,
    '{ALERT_TYPE_VAT_DEADLINE_RISK}' AS alert_type,
    vat.severity AS severity,
    CONCAT('VAT due in ', CAST(vat.days_to_due AS STRING), ' days') AS title,
    CONCAT(
      'VAT due date ', CAST(vat.due_date AS STRING),
      ' (', CAST(vat.days_to_due AS STRING), ' days). ',
      'Estimated net VAT position GBP ',
      COALESCE(FORMAT('%.2f', vat.net_vat_position_gbp), 'unknown'),
      '. ',
      IF(vat.vat_scheme IS NULL, 'Advisory only; scheme not configured. ', ''),
      'Check with accountant before filing or payment.'
    ) AS summary,
    @now AS created_at,
    TO_JSON(
      STRUCT(
        ARRAY_CONCAT(
          [STRUCT('bq_query_hash' AS type, TO_HEX(SHA256(TO_BYTES('vat_reminders'))) AS uri)],
          ARRAY(
            SELECT AS STRUCT 'gcs_uri' AS type, uri AS uri
            FROM UNNEST([vat.vat_evidence_link]) AS uri
            WHERE uri IS NOT NULL
          )
        ) AS evidence_links,
        COALESCE(vat.vat_due_gbp, 0) AS computed_impact_gbp,
        0.74 AS confidence,
        'Review VAT figures and check with accountant before any filing or payment.'
          AS recommended_next_step,
        [vat.vat_period_id] AS source_record_ids,
        NULL AS impact_pct_of_sales,
        [
          CONCAT('days_to_due_', CAST(vat.days_to_due AS STRING))
        ] AS confidence_reason_codes,
        STRUCT(
          CAST(vat.due_date AS STRING) AS due_date,
          vat.days_to_due AS days_to_due,
          vat.vat_snapshot_source AS vat_snapshot_source,
          CAST(vat.vat_snapshot_as_of AS STRING) AS vat_snapshot_as_of,
          vat.net_vat_position_gbp AS net_vat_position_gbp,
          vat.vat_due_gbp AS vat_due_gbp
        ) AS calculation_snapshot,
        NULL AS approval_required,
        NULL AS approver_roles
      )
    ) AS evidence_bundle_json,
    NULL AS linked_task_id
  FROM vat_reminders AS vat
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
MERGE {tasks} AS target
USING (
  SELECT
    risk.tenant_id AS tenant_id,
    CONCAT(
      'task_',
      TO_HEX(
        SHA256(
          TO_BYTES(
            CONCAT(
              risk.tenant_id,
              '|',
              risk.vat_period_id,
              '|',
              CAST(risk.due_date AS STRING),
              '|',
              CAST(risk.days_to_due AS STRING),
              '|',
              '{TASK_TYPE_CASHFLOW_BUFFER_RISK}'
            )
          )
        )
      )
    ) AS task_id,
    @site_id AS site_id,
    '{TASK_TYPE_CASHFLOW_BUFFER_RISK}' AS task_type,
    CONCAT('Cash buffer risk for VAT due in ', CAST(risk.days_to_due AS STRING), ' days')
      AS title,
    CONCAT(
      'Projected balance after VAT due GBP ',
      COALESCE(FORMAT('%.2f', risk.projected_balance_gbp), 'unknown'),
      ' vs buffer target GBP ',
      COALESCE(FORMAT('%.2f', risk.buffer_target_gbp), 'unknown'),
      '. VAT due date ',
      CAST(risk.due_date AS STRING),
      ' (', CAST(risk.days_to_due AS STRING), ' days). ',
      'No filing or payment is initiated by Hospo OS.'
    ) AS summary,
    risk.severity AS severity,
    'open' AS status,
    'Owner' AS assigned_role,
    @now AS created_at,
    NULL AS updated_at,
    TIMESTAMP(risk.due_date) AS due_at,
    TO_JSON(
      STRUCT(
        ARRAY_CONCAT(
          [STRUCT('bq_query_hash' AS type, TO_HEX(SHA256(TO_BYTES('vat_buffer_risk'))) AS uri)],
          ARRAY(
            SELECT AS STRUCT 'gcs_uri' AS type, uri AS uri
            FROM UNNEST([risk.vat_evidence_link]) AS uri
            WHERE uri IS NOT NULL
          )
        ) AS evidence_links,
        COALESCE(risk.buffer_gap_gbp, 0) AS computed_impact_gbp,
        0.82 AS confidence,
        'Ring-fence cash buffer and check with accountant before any filing or payment.'
          AS recommended_next_step,
        [risk.vat_period_id] AS source_record_ids,
        NULL AS impact_pct_of_sales,
        [
          'buffer_rule',
          CONCAT('days_to_due_', CAST(risk.days_to_due AS STRING))
        ] AS confidence_reason_codes,
        STRUCT(
          CAST(risk.due_date AS STRING) AS due_date,
          risk.days_to_due AS days_to_due,
          risk.vat_snapshot_source AS vat_snapshot_source,
          CAST(risk.vat_snapshot_as_of AS STRING) AS vat_snapshot_as_of,
          risk.net_vat_position_gbp AS net_vat_position_gbp,
          risk.vat_due_gbp AS vat_due_gbp,
          risk.total_balance_gbp AS total_balance_gbp,
          CAST(risk.balance_as_of AS STRING) AS balance_as_of,
          risk.projected_balance_gbp AS projected_balance_gbp,
          risk.buffer_target_gbp AS buffer_target_gbp,
          risk.buffer_mode AS buffer_mode,
          risk.buffer_value AS buffer_value,
          risk.weekly_sales_gbp AS weekly_sales_gbp,
          risk.monthly_sales_gbp AS monthly_sales_gbp,
          risk.buffer_gap_gbp AS buffer_gap_gbp
        ) AS calculation_snapshot,
        NULL AS approval_required,
        NULL AS approver_roles
      )
    ) AS evidence_bundle_json,
    NULL AS approval_required,
    NULL AS approver_roles
  FROM buffer_risks AS risk
  WHERE risk.buffer_risk = TRUE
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
  FROM (
    SELECT
      risk.tenant_id AS tenant_id,
      CONCAT(
        'task_',
        TO_HEX(
          SHA256(
            TO_BYTES(
              CONCAT(
                risk.tenant_id,
                '|',
                risk.vat_period_id,
                '|',
                CAST(risk.due_date AS STRING),
                '|',
                CAST(risk.days_to_due AS STRING),
                '|',
                '{TASK_TYPE_CASHFLOW_BUFFER_RISK}'
              )
            )
          )
        )
      ) AS task_id,
      @site_id AS site_id,
      '{TASK_TYPE_CASHFLOW_BUFFER_RISK}' AS task_type,
      CONCAT('Cash buffer risk for VAT due in ', CAST(risk.days_to_due AS STRING), ' days')
        AS title,
      CONCAT(
        'Projected balance after VAT due GBP ',
        COALESCE(FORMAT('%.2f', risk.projected_balance_gbp), 'unknown'),
        ' vs buffer target GBP ',
        COALESCE(FORMAT('%.2f', risk.buffer_target_gbp), 'unknown'),
        '. VAT due date ',
        CAST(risk.due_date AS STRING),
        ' (', CAST(risk.days_to_due AS STRING), ' days). ',
        'No filing or payment is initiated by Hospo OS.'
      ) AS summary,
      risk.severity AS severity,
      'open' AS status,
      'Owner' AS assigned_role,
      @now AS created_at,
      NULL AS updated_at,
      TIMESTAMP(risk.due_date) AS due_at,
      TO_JSON(
        STRUCT(
          ARRAY_CONCAT(
            [STRUCT('bq_query_hash' AS type, TO_HEX(SHA256(TO_BYTES('vat_buffer_risk'))) AS uri)],
            ARRAY(
              SELECT AS STRUCT 'gcs_uri' AS type, uri AS uri
              FROM UNNEST([risk.vat_evidence_link]) AS uri
              WHERE uri IS NOT NULL
            )
          ) AS evidence_links,
          COALESCE(risk.buffer_gap_gbp, 0) AS computed_impact_gbp,
          0.82 AS confidence,
          'Ring-fence cash buffer and check with accountant before any filing or payment.'
            AS recommended_next_step,
          [risk.vat_period_id] AS source_record_ids,
          NULL AS impact_pct_of_sales,
          [
            'buffer_rule',
            CONCAT('days_to_due_', CAST(risk.days_to_due AS STRING))
          ] AS confidence_reason_codes,
          STRUCT(
            CAST(risk.due_date AS STRING) AS due_date,
            risk.days_to_due AS days_to_due,
            risk.vat_snapshot_source AS vat_snapshot_source,
            CAST(risk.vat_snapshot_as_of AS STRING) AS vat_snapshot_as_of,
            risk.net_vat_position_gbp AS net_vat_position_gbp,
            risk.vat_due_gbp AS vat_due_gbp,
            risk.total_balance_gbp AS total_balance_gbp,
            CAST(risk.balance_as_of AS STRING) AS balance_as_of,
            risk.projected_balance_gbp AS projected_balance_gbp,
            risk.buffer_target_gbp AS buffer_target_gbp,
            risk.buffer_mode AS buffer_mode,
            risk.buffer_value AS buffer_value,
            risk.weekly_sales_gbp AS weekly_sales_gbp,
            risk.monthly_sales_gbp AS monthly_sales_gbp,
            risk.buffer_gap_gbp AS buffer_gap_gbp
          ) AS calculation_snapshot,
          NULL AS approval_required,
          NULL AS approver_roles
        )
      ) AS evidence_bundle_json,
      NULL AS approval_required,
      NULL AS approver_roles
    FROM buffer_risks AS risk
    WHERE risk.buffer_risk = TRUE
  ) AS src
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
    risk.tenant_id AS tenant_id,
    CONCAT(
      'alert_',
      TO_HEX(
        SHA256(
          TO_BYTES(
            CONCAT(
              risk.tenant_id,
              '|',
              risk.vat_period_id,
              '|',
              CAST(risk.due_date AS STRING),
              '|',
              CAST(risk.days_to_due AS STRING),
              '|',
              '{ALERT_TYPE_CASHFLOW_BUFFER_RISK}'
            )
          )
        )
      )
    ) AS alert_id,
    @site_id AS site_id,
    '{ALERT_TYPE_CASHFLOW_BUFFER_RISK}' AS alert_type,
    risk.severity AS severity,
    CONCAT('Cash buffer risk for VAT due in ', CAST(risk.days_to_due AS STRING), ' days')
      AS title,
    CONCAT(
      'Projected balance after VAT due GBP ',
      COALESCE(FORMAT('%.2f', risk.projected_balance_gbp), 'unknown'),
      ' vs buffer target GBP ',
      COALESCE(FORMAT('%.2f', risk.buffer_target_gbp), 'unknown'),
      '. VAT due date ',
      CAST(risk.due_date AS STRING),
      ' (', CAST(risk.days_to_due AS STRING), ' days). ',
      'Check with accountant before filing or payment.'
    ) AS summary,
    @now AS created_at,
    TO_JSON(
      STRUCT(
        ARRAY_CONCAT(
          [STRUCT('bq_query_hash' AS type, TO_HEX(SHA256(TO_BYTES('vat_buffer_risk'))) AS uri)],
          ARRAY(
            SELECT AS STRUCT 'gcs_uri' AS type, uri AS uri
            FROM UNNEST([risk.vat_evidence_link]) AS uri
            WHERE uri IS NOT NULL
          )
        ) AS evidence_links,
        COALESCE(risk.buffer_gap_gbp, 0) AS computed_impact_gbp,
        0.84 AS confidence,
        'Ring-fence cash buffer and check with accountant before any filing or payment.'
          AS recommended_next_step,
        [risk.vat_period_id] AS source_record_ids,
        NULL AS impact_pct_of_sales,
        [
          'buffer_rule',
          CONCAT('days_to_due_', CAST(risk.days_to_due AS STRING))
        ] AS confidence_reason_codes,
        STRUCT(
          CAST(risk.due_date AS STRING) AS due_date,
          risk.days_to_due AS days_to_due,
          risk.vat_snapshot_source AS vat_snapshot_source,
          CAST(risk.vat_snapshot_as_of AS STRING) AS vat_snapshot_as_of,
          risk.net_vat_position_gbp AS net_vat_position_gbp,
          risk.vat_due_gbp AS vat_due_gbp,
          risk.total_balance_gbp AS total_balance_gbp,
          CAST(risk.balance_as_of AS STRING) AS balance_as_of,
          risk.projected_balance_gbp AS projected_balance_gbp,
          risk.buffer_target_gbp AS buffer_target_gbp,
          risk.buffer_mode AS buffer_mode,
          risk.buffer_value AS buffer_value,
          risk.weekly_sales_gbp AS weekly_sales_gbp,
          risk.monthly_sales_gbp AS monthly_sales_gbp,
          risk.buffer_gap_gbp AS buffer_gap_gbp
        ) AS calculation_snapshot,
        NULL AS approval_required,
        NULL AS approver_roles
      )
    ) AS evidence_bundle_json,
    NULL AS linked_task_id
  FROM buffer_risks AS risk
  WHERE risk.buffer_risk = TRUE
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
