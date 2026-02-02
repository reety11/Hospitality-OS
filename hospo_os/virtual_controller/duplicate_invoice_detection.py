from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from hospo_os.storage import BigQueryAdapter
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES
from hospo_os.virtual_controller.schemas import EventEnvelope

DEFAULT_PROCESSING_SOURCE = "virtual_controller"
TASK_TYPE_DUPLICATE_INVOICE = "invoice.duplicate_suspected"
DEFAULT_DATE_WINDOW_DAYS = 7


class DuplicateInvoiceDetectionError(RuntimeError):
    pass


@dataclass(frozen=True)
class DuplicateInvoiceDetectionOutcome:
    status: str
    invoice_id: str
    task_type: str
    date_window_days: int


class DuplicateInvoiceDetectionJob:
    def __init__(
        self,
        *,
        bq: BigQueryAdapter,
        date_window_days: int | None = None,
    ) -> None:
        self._bq = bq
        self._date_window_days = date_window_days or DEFAULT_DATE_WINDOW_DAYS

    def detect(
        self,
        *,
        event: EventEnvelope,
        now: datetime | None = None,
    ) -> DuplicateInvoiceDetectionOutcome:
        if event.event_type != "invoice.processed":
            return DuplicateInvoiceDetectionOutcome(
                status="skipped",
                invoice_id="",
                task_type=TASK_TYPE_DUPLICATE_INVOICE,
                date_window_days=self._date_window_days,
            )

        cleaned_tenant = event.tenant_id.strip()
        if not cleaned_tenant:
            raise DuplicateInvoiceDetectionError("Missing tenant_id")

        payload = event.payload or {}
        invoice_id = str(payload.get("invoice_id") or "").strip()
        if not invoice_id:
            raise DuplicateInvoiceDetectionError("Missing invoice_id")

        timestamp = now or datetime.now(timezone.utc)
        dataset = self._bq.dataset_for_tenant(cleaned_tenant)
        sql = _build_duplicate_detection_query(
            dataset=dataset,
            invoice_headers_table=VIRTUAL_CONTROLLER_TABLES["invoice_headers"].name,
            tasks_table=VIRTUAL_CONTROLLER_TABLES["tasks"].name,
            audit_log_table=VIRTUAL_CONTROLLER_TABLES["audit_log"].name,
            bq=self._bq,
        )
        params = {
            "tenant_id": cleaned_tenant,
            "invoice_id": invoice_id,
            "site_id": event.site_id,
            "now": timestamp,
            "date_window_days": self._date_window_days,
        }
        self._bq.query(sql, params)

        return DuplicateInvoiceDetectionOutcome(
            status="submitted",
            invoice_id=invoice_id,
            task_type=TASK_TYPE_DUPLICATE_INVOICE,
            date_window_days=self._date_window_days,
        )


def _build_duplicate_detection_query(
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
WITH base AS (
  SELECT
    tenant_id,
    invoice_id,
    supplier_key,
    invoice_number,
    invoice_date,
    gross_total_gbp,
    evidence_gcs_uri
  FROM {headers}
  WHERE tenant_id = @tenant_id
    AND invoice_id = @invoice_id
    AND invoice_number IS NOT NULL
    AND invoice_number != ''
),
matches AS (
  SELECT
    base.tenant_id AS tenant_id,
    base.invoice_id AS invoice_id,
    other.invoice_id AS duplicate_invoice_id,
    base.supplier_key AS supplier_key,
    base.invoice_number AS invoice_number,
    base.invoice_date AS invoice_date,
    other.invoice_date AS duplicate_invoice_date,
    base.gross_total_gbp AS gross_total_gbp,
    base.evidence_gcs_uri AS base_evidence,
    other.evidence_gcs_uri AS duplicate_evidence,
    ABS(DATE_DIFF(other.invoice_date, base.invoice_date, DAY)) AS date_delta_days
  FROM base
  JOIN {headers} other
    ON other.tenant_id = base.tenant_id
   AND other.supplier_key = base.supplier_key
   AND other.invoice_number = base.invoice_number
   AND other.gross_total_gbp = base.gross_total_gbp
   AND other.invoice_id != base.invoice_id
  WHERE base.invoice_date IS NOT NULL
    AND other.invoice_date IS NOT NULL
    AND ABS(DATE_DIFF(other.invoice_date, base.invoice_date, DAY)) <= @date_window_days
),
task_source AS (
  SELECT
    match.tenant_id AS tenant_id,
    CONCAT(
      'task_',
      TO_HEX(
        SHA256(
          TO_BYTES(
            CONCAT(
              match.tenant_id,
              '|',
              LEAST(match.invoice_id, match.duplicate_invoice_id),
              '|',
              GREATEST(match.invoice_id, match.duplicate_invoice_id),
              '|',
              '{TASK_TYPE_DUPLICATE_INVOICE}'
            )
          )
        )
      )
    ) AS task_id,
    @site_id AS site_id,
    '{TASK_TYPE_DUPLICATE_INVOICE}' AS task_type,
    CONCAT('Possible duplicate invoice: ', match.invoice_number) AS title,
    CONCAT(
      'Supplier ',
      match.supplier_key,
      ' invoice ',
      match.invoice_number,
      ' for GBP ',
      FORMAT('%.2f', match.gross_total_gbp),
      ' appears multiple times (dates ',
      COALESCE(CAST(match.invoice_date AS STRING), 'unknown'),
      ' and ',
      COALESCE(CAST(match.duplicate_invoice_date AS STRING), 'unknown'),
      ', ',
      CAST(match.date_delta_days AS STRING),
      ' day(s) apart). ',
      'Review and void the duplicate if confirmed.'
    ) AS summary,
    'P1' AS severity,
    'open' AS status,
    'Finance' AS assigned_role,
    @now AS created_at,
    NULL AS updated_at,
    NULL AS due_at,
    TO_JSON(
      STRUCT(
        [
          STRUCT('gcs_uri' AS type, match.base_evidence AS uri),
          STRUCT('gcs_uri' AS type, match.duplicate_evidence AS uri)
        ] AS evidence_links,
        match.gross_total_gbp AS computed_impact_gbp,
        0.8 AS confidence,
        'Review invoice entries and void any duplicate charges.' AS recommended_next_step,
        [match.invoice_id, match.duplicate_invoice_id] AS source_record_ids,
        NULL AS impact_pct_of_sales,
        ['supplier_number_amount_match', 'date_fuzzy_match'] AS confidence_reason_codes,
        STRUCT(
          CAST(match.invoice_date AS STRING) AS window_start,
          CAST(match.duplicate_invoice_date AS STRING) AS window_end,
          @date_window_days AS date_window_days,
          match.date_delta_days AS date_delta_days
        ) AS calculation_snapshot,
        NULL AS approval_required,
        NULL AS approver_roles
      )
    ) AS evidence_bundle_json,
    NULL AS approval_required,
    NULL AS approver_roles
  FROM matches match
)
MERGE {tasks} AS target
USING task_source AS source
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
