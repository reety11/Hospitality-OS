from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from hospo_os.storage import BigQueryAdapter
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES
from hospo_os.virtual_controller.schemas import EventEnvelope

DEFAULT_PROCESSING_SOURCE = "virtual_controller"
TASK_TYPE_MISSING_INVOICE = "invoice.missing_from_statement"


class StatementReconciliationError(RuntimeError):
    pass


@dataclass(frozen=True)
class StatementReconciliationOutcome:
    status: str
    statement_document_id: str
    supplier_key: str
    task_type: str


class StatementReconciliationJob:
    def __init__(self, *, bq: BigQueryAdapter) -> None:
        self._bq = bq

    def reconcile(
        self,
        *,
        event: EventEnvelope,
        now: datetime | None = None,
    ) -> StatementReconciliationOutcome:
        if event.event_type != "supplier_statement.processed":
            return StatementReconciliationOutcome(
                status="skipped",
                statement_document_id="",
                supplier_key="",
                task_type=TASK_TYPE_MISSING_INVOICE,
            )

        cleaned_tenant = event.tenant_id.strip()
        if not cleaned_tenant:
            raise StatementReconciliationError("Missing tenant_id")

        payload = event.payload or {}
        statement_document_id = str(payload.get("statement_document_id") or "").strip()
        if not statement_document_id:
            raise StatementReconciliationError("Missing statement_document_id")

        supplier_key = str(payload.get("supplier_key") or "unknown_supplier").strip()
        if not supplier_key:
            supplier_key = "unknown_supplier"

        timestamp = now or datetime.now(timezone.utc)
        dataset = self._bq.dataset_for_tenant(cleaned_tenant)
        sql = _build_reconciliation_query(
            dataset=dataset,
            statement_refs_table=VIRTUAL_CONTROLLER_TABLES["supplier_statement_refs"].name,
            invoice_headers_table=VIRTUAL_CONTROLLER_TABLES["invoice_headers"].name,
            tasks_table=VIRTUAL_CONTROLLER_TABLES["tasks"].name,
            audit_log_table=VIRTUAL_CONTROLLER_TABLES["audit_log"].name,
            bq=self._bq,
        )
        params = {
            "tenant_id": cleaned_tenant,
            "statement_document_id": statement_document_id,
            "supplier_key": supplier_key,
            "site_id": event.site_id,
            "now": timestamp,
        }
        self._bq.query(sql, params)

        return StatementReconciliationOutcome(
            status="submitted",
            statement_document_id=statement_document_id,
            supplier_key=supplier_key,
            task_type=TASK_TYPE_MISSING_INVOICE,
        )


def _build_reconciliation_query(
    *,
    dataset: str,
    statement_refs_table: str,
    invoice_headers_table: str,
    tasks_table: str,
    audit_log_table: str,
    bq: BigQueryAdapter,
) -> str:
    refs = bq.qualified_table(dataset, statement_refs_table)
    headers = bq.qualified_table(dataset, invoice_headers_table)
    tasks = bq.qualified_table(dataset, tasks_table)
    audit_log = bq.qualified_table(dataset, audit_log_table)

    return f"""
WITH statement_refs AS (
  SELECT
    tenant_id,
    statement_document_id,
    supplier_key,
    invoice_number,
    invoice_date,
    invoice_amount_gbp,
    evidence_gcs_uri
  FROM {refs}
  WHERE tenant_id = @tenant_id
    AND statement_document_id = @statement_document_id
    AND supplier_key = @supplier_key
),
period AS (
  SELECT MIN(invoice_date) AS period_start,
         MAX(invoice_date) AS period_end
  FROM statement_refs
),
missing AS (
  SELECT ref.*
  FROM statement_refs ref
  LEFT JOIN {headers} hdr
    ON hdr.tenant_id = ref.tenant_id
   AND hdr.supplier_key = ref.supplier_key
   AND hdr.invoice_number = ref.invoice_number
  WHERE hdr.invoice_id IS NULL
),
task_source AS (
  SELECT
    ref.tenant_id AS tenant_id,
    CONCAT(
      'task_',
      TO_HEX(
        SHA256(
          TO_BYTES(
            CONCAT(
              ref.tenant_id,
              '|',
              ref.statement_document_id,
              '|',
              ref.invoice_number,
              '|',
              '{TASK_TYPE_MISSING_INVOICE}'
            )
          )
        )
      )
    ) AS task_id,
    @site_id AS site_id,
    '{TASK_TYPE_MISSING_INVOICE}' AS task_type,
    CONCAT('Missing invoice on statement: ', ref.invoice_number) AS title,
    CONCAT(
      'Supplier ', ref.supplier_key, '. ',
      'Statement period ',
      COALESCE(CAST(period.period_start AS STRING), 'unknown'),
      ' to ',
      COALESCE(CAST(period.period_end AS STRING), 'unknown'),
      '. ',
      'Missing invoice(s): ',
      ref.invoice_number,
      ' (',
      COALESCE(CAST(ref.invoice_date AS STRING), 'unknown date'),
      ', GBP ',
      FORMAT('%.2f', ref.invoice_amount_gbp),
      '). ',
      'Suggested action: request invoice copy from supplier and upload to Hospo OS.'
    ) AS summary,
    'P1' AS severity,
    'open' AS status,
    'GM' AS assigned_role,
    @now AS created_at,
    NULL AS updated_at,
    NULL AS due_at,
    TO_JSON(
      STRUCT(
        [STRUCT('gcs_uri' AS type, ref.evidence_gcs_uri AS uri)] AS evidence_links,
        ref.invoice_amount_gbp AS computed_impact_gbp,
        0.7 AS confidence,
        'Request missing invoice from supplier or upload to Hospo OS.' AS recommended_next_step,
        [
          ref.statement_document_id,
          FORMAT(
            '%s|%s|%0.2f',
            ref.invoice_number,
            COALESCE(CAST(ref.invoice_date AS STRING), 'unknown'),
            ref.invoice_amount_gbp
          )
        ] AS source_record_ids,
        NULL AS impact_pct_of_sales,
        NULL AS confidence_reason_codes,
        STRUCT(
          CAST(period.period_start AS STRING) AS window_start,
          CAST(period.period_end AS STRING) AS window_end
        ) AS calculation_snapshot,
        NULL AS approval_required,
        NULL AS approver_roles
      )
    ) AS evidence_bundle_json,
    NULL AS approval_required,
    NULL AS approver_roles
  FROM missing ref
  CROSS JOIN period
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
