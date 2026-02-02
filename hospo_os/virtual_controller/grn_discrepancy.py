from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Sequence

from hospo_os.storage import BigQueryAdapter
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES
from hospo_os.virtual_controller.schemas import EventEnvelope, GRNDiscrepancy

DEFAULT_PROCESSING_SOURCE = "virtual_controller"
EVENT_TYPE_GRN_DISCREPANCY = "grn.discrepancy.detected"
TASK_TYPE_GRN_UNDER_DELIVERY = "grn.under_delivery"
DEFAULT_MATCH_WINDOW_DAYS = 60
DEFAULT_AMOUNT_TOLERANCE_GBP = 0.5
DEFAULT_QTY_TOLERANCE = 0.01


class GrnDiscrepancyError(RuntimeError):
    pass


class GrnCreditNoteMatchError(RuntimeError):
    pass


@dataclass(frozen=True)
class InventoryGrnDiscrepancy:
    delivery_id: str
    supplier_key: str
    item_key: str
    po_qty: float
    received_qty: float
    source_record_id: str
    discrepancy_qty: float | None = None
    unit_cost_estimate_gbp: float | None = None
    estimated_credit_value_gbp: float | None = None
    occurred_at: datetime | None = None
    source_system: str | None = None
    site_id: str | None = None

    def to_event_payload(self, *, tenant_id: str, site_id: str | None = None) -> dict[str, Any]:
        resolved_site_id = (site_id or self.site_id or "").strip()
        if not resolved_site_id:
            raise GrnDiscrepancyError("Missing site_id for GRN discrepancy payload")
        payload = {
            "schema_version": "0.1",
            "tenant_id": tenant_id,
            "site_id": resolved_site_id,
            "delivery_id": self.delivery_id,
            "supplier_key": self.supplier_key,
            "item_key": self.item_key,
            "po_qty": self.po_qty,
            "received_qty": self.received_qty,
            "discrepancy_qty": self.discrepancy_qty,
            "unit_cost_estimate_gbp": self.unit_cost_estimate_gbp,
            "estimated_credit_value_gbp": self.estimated_credit_value_gbp,
            "occurred_at": (self.occurred_at or datetime.now(timezone.utc)).isoformat(),
            "source_record_id": self.source_record_id,
            "source_system": self.source_system,
        }
        return payload


class InventoryConnector:
    def list_grn_discrepancies(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        since: datetime | None = None,
    ) -> Sequence[InventoryGrnDiscrepancy]:
        raise NotImplementedError


class InMemoryInventoryConnector(InventoryConnector):
    def __init__(
        self,
        discrepancies: Sequence[InventoryGrnDiscrepancy] | None = None,
    ) -> None:
        self._discrepancies = list(discrepancies or [])
        self._requests: list[tuple[str, str | None, datetime | None]] = []

    def list_grn_discrepancies(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        since: datetime | None = None,
    ) -> Sequence[InventoryGrnDiscrepancy]:
        self._requests.append((tenant_id, site_id, since))
        return tuple(self._discrepancies)

    def list_requests(self) -> list[tuple[str, str | None, datetime | None]]:
        return list(self._requests)


@dataclass(frozen=True)
class GrnDiscrepancyOutcome:
    status: str
    task_type: str
    delivery_id: str
    item_key: str
    estimated_credit_value_gbp: float | None


@dataclass(frozen=True)
class GrnCreditNoteMatchOutcome:
    status: str
    task_type: str
    invoice_id: str
    match_window_days: int


class GrnDiscrepancyWorkflow:
    def __init__(
        self,
        *,
        bq: BigQueryAdapter,
        match_window_days: int | None = None,
        amount_tolerance_gbp: float | None = None,
        qty_tolerance: float | None = None,
    ) -> None:
        self._bq = bq
        self._match_window_days = match_window_days or DEFAULT_MATCH_WINDOW_DAYS
        self._amount_tolerance_gbp = (
            amount_tolerance_gbp
            if amount_tolerance_gbp is not None
            else DEFAULT_AMOUNT_TOLERANCE_GBP
        )
        self._qty_tolerance = qty_tolerance or DEFAULT_QTY_TOLERANCE

    def ingest_event(
        self,
        *,
        event: EventEnvelope,
        now: datetime | None = None,
    ) -> GrnDiscrepancyOutcome:
        if event.event_type != EVENT_TYPE_GRN_DISCREPANCY:
            return GrnDiscrepancyOutcome(
                status="skipped",
                task_type=TASK_TYPE_GRN_UNDER_DELIVERY,
                delivery_id="",
                item_key="",
                estimated_credit_value_gbp=None,
            )

        cleaned_tenant = event.tenant_id.strip()
        if not cleaned_tenant:
            raise GrnDiscrepancyError("Missing tenant_id")

        discrepancy = _build_discrepancy_from_event(event)
        dataset = self._bq.dataset_for_tenant(cleaned_tenant)
        table = VIRTUAL_CONTROLLER_TABLES["grn_discrepancies"]
        row = {
            "tenant_id": discrepancy.tenant_id,
            "site_id": discrepancy.site_id,
            "delivery_id": discrepancy.delivery_id,
            "supplier_key": discrepancy.supplier_key,
            "item_key": discrepancy.item_key,
            "po_qty": discrepancy.po_qty,
            "received_qty": discrepancy.received_qty,
            "discrepancy_qty": discrepancy.discrepancy_qty,
            "unit_cost_estimate_gbp": discrepancy.unit_cost_estimate_gbp,
            "estimated_credit_value_gbp": discrepancy.estimated_credit_value_gbp,
            "occurred_at": discrepancy.occurred_at,
            "source_record_id": discrepancy.source_record_id,
            "source_system": discrepancy.source_system,
        }
        self._bq.upsert(table, dataset, row)

        timestamp = now or datetime.now(timezone.utc)
        task_sql = _build_grn_task_query(
            dataset=dataset,
            grn_table=table.name,
            tasks_table=VIRTUAL_CONTROLLER_TABLES["tasks"].name,
            audit_log_table=VIRTUAL_CONTROLLER_TABLES["audit_log"].name,
            bq=self._bq,
        )
        params = {
            "tenant_id": discrepancy.tenant_id,
            "delivery_id": discrepancy.delivery_id,
            "item_key": discrepancy.item_key,
            "now": timestamp,
        }
        self._bq.query(task_sql, params)

        return GrnDiscrepancyOutcome(
            status="submitted",
            task_type=TASK_TYPE_GRN_UNDER_DELIVERY,
            delivery_id=discrepancy.delivery_id,
            item_key=discrepancy.item_key,
            estimated_credit_value_gbp=discrepancy.estimated_credit_value_gbp,
        )

    def ingest_from_connector(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        connector: InventoryConnector,
        now: datetime | None = None,
        since: datetime | None = None,
    ) -> tuple[GrnDiscrepancyOutcome, ...]:
        cleaned_tenant = tenant_id.strip()
        if not cleaned_tenant:
            raise GrnDiscrepancyError("Missing tenant_id")
        records = connector.list_grn_discrepancies(
            tenant_id=cleaned_tenant,
            site_id=site_id,
            since=since,
        )
        timestamp = now or datetime.now(timezone.utc)
        outcomes: list[GrnDiscrepancyOutcome] = []
        for record in records:
            event = build_grn_discrepancy_event(
                tenant_id=cleaned_tenant,
                site_id=site_id,
                record=record,
                received_at=timestamp,
            )
            outcomes.append(self.ingest_event(event=event, now=timestamp))
        return tuple(outcomes)

    def match_credit_note_event(
        self,
        *,
        event: EventEnvelope,
        now: datetime | None = None,
    ) -> GrnCreditNoteMatchOutcome:
        if event.event_type != "invoice.processed":
            return GrnCreditNoteMatchOutcome(
                status="skipped",
                task_type=TASK_TYPE_GRN_UNDER_DELIVERY,
                invoice_id="",
                match_window_days=self._match_window_days,
            )

        payload = event.payload or {}
        if not payload.get("is_credit_note"):
            return GrnCreditNoteMatchOutcome(
                status="skipped",
                task_type=TASK_TYPE_GRN_UNDER_DELIVERY,
                invoice_id=str(payload.get("invoice_id") or "").strip(),
                match_window_days=self._match_window_days,
            )

        cleaned_tenant = event.tenant_id.strip()
        if not cleaned_tenant:
            raise GrnCreditNoteMatchError("Missing tenant_id")

        invoice_id = str(payload.get("invoice_id") or "").strip()
        if not invoice_id:
            raise GrnCreditNoteMatchError("Missing invoice_id")

        timestamp = now or datetime.now(timezone.utc)
        dataset = self._bq.dataset_for_tenant(cleaned_tenant)
        match_sql = _build_grn_credit_note_match_query(
            dataset=dataset,
            invoice_headers_table=VIRTUAL_CONTROLLER_TABLES["invoice_headers"].name,
            invoice_lines_table=VIRTUAL_CONTROLLER_TABLES["invoice_lines"].name,
            grn_table=VIRTUAL_CONTROLLER_TABLES["grn_discrepancies"].name,
            tasks_table=VIRTUAL_CONTROLLER_TABLES["tasks"].name,
            bq=self._bq,
        )
        params = {
            "tenant_id": cleaned_tenant,
            "invoice_id": invoice_id,
            "now": timestamp,
            "match_window_days": self._match_window_days,
            "amount_tolerance_gbp": self._amount_tolerance_gbp,
            "qty_tolerance": self._qty_tolerance,
        }
        self._bq.query(match_sql, params)

        return GrnCreditNoteMatchOutcome(
            status="submitted",
            task_type=TASK_TYPE_GRN_UNDER_DELIVERY,
            invoice_id=invoice_id,
            match_window_days=self._match_window_days,
        )


def build_grn_discrepancy_event(
    *,
    tenant_id: str,
    site_id: str | None,
    record: InventoryGrnDiscrepancy,
    received_at: datetime | None = None,
) -> EventEnvelope:
    cleaned_tenant = tenant_id.strip()
    if not cleaned_tenant:
        raise GrnDiscrepancyError("Missing tenant_id")
    payload = record.to_event_payload(tenant_id=cleaned_tenant, site_id=site_id)
    delivery_id = str(payload.get("delivery_id") or "").strip()
    item_key = str(payload.get("item_key") or "").strip()
    if not delivery_id or not item_key:
        raise GrnDiscrepancyError("Missing delivery_id or item_key")
    idempotency_key = build_grn_discrepancy_idempotency_key(
        tenant_id=cleaned_tenant,
        delivery_id=delivery_id,
        item_key=item_key,
    )
    occurred_at = _coerce_datetime(payload.get("occurred_at")) or datetime.now(timezone.utc)
    received = received_at or datetime.now(timezone.utc)
    source_system = str(payload.get("source_system") or DEFAULT_PROCESSING_SOURCE)
    source_record_id = str(payload.get("source_record_id") or "").strip() or None
    return EventEnvelope(
        event_id=f"evt_{_hash_string(idempotency_key)}",
        event_type=EVENT_TYPE_GRN_DISCREPANCY,
        occurred_at=occurred_at,
        received_at=received,
        tenant_id=cleaned_tenant,
        site_id=payload.get("site_id"),
        source_system=source_system,
        source_record_id=source_record_id,
        correlation_id=None,
        idempotency_key=idempotency_key,
        payload=payload,
    )


def build_grn_discrepancy_idempotency_key(
    *,
    tenant_id: str,
    delivery_id: str,
    item_key: str,
) -> str:
    cleaned_tenant = tenant_id.strip()
    if not cleaned_tenant:
        raise GrnDiscrepancyError("Missing tenant_id")
    if not delivery_id:
        raise GrnDiscrepancyError("Missing delivery_id")
    if not item_key:
        raise GrnDiscrepancyError("Missing item_key")
    return f"{cleaned_tenant}|{delivery_id}|{item_key}"


def _build_discrepancy_from_event(event: EventEnvelope) -> GRNDiscrepancy:
    payload = dict(event.payload or {})
    payload.setdefault("tenant_id", event.tenant_id)
    payload.setdefault("site_id", event.site_id)
    payload.setdefault("source_system", event.source_system)
    payload.setdefault("source_record_id", event.source_record_id)
    payload.setdefault("occurred_at", event.occurred_at)

    tenant_id = str(payload.get("tenant_id") or "").strip()
    site_id = str(payload.get("site_id") or "").strip()
    delivery_id = str(payload.get("delivery_id") or "").strip()
    supplier_key = str(payload.get("supplier_key") or "").strip()
    item_key = str(payload.get("item_key") or "").strip()
    source_record_id = str(payload.get("source_record_id") or "").strip()

    if not tenant_id:
        raise GrnDiscrepancyError("Missing tenant_id")
    if not site_id:
        raise GrnDiscrepancyError("Missing site_id")
    if not delivery_id:
        raise GrnDiscrepancyError("Missing delivery_id")
    if not supplier_key:
        raise GrnDiscrepancyError("Missing supplier_key")
    if not item_key:
        raise GrnDiscrepancyError("Missing item_key")
    if not source_record_id:
        raise GrnDiscrepancyError("Missing source_record_id")

    po_qty = _coerce_float(payload.get("po_qty"))
    received_qty = _coerce_float(payload.get("received_qty"))
    discrepancy_qty = _coerce_float(payload.get("discrepancy_qty"))
    if discrepancy_qty is None and po_qty is not None and received_qty is not None:
        discrepancy_qty = po_qty - received_qty

    unit_cost_estimate = _coerce_float(payload.get("unit_cost_estimate_gbp"))
    estimated_credit = _coerce_float(payload.get("estimated_credit_value_gbp"))
    if estimated_credit is None and discrepancy_qty is not None and unit_cost_estimate is not None:
        estimated_credit = discrepancy_qty * unit_cost_estimate

    if po_qty is None:
        raise GrnDiscrepancyError("Missing po_qty")
    if received_qty is None:
        raise GrnDiscrepancyError("Missing received_qty")
    if discrepancy_qty is None:
        raise GrnDiscrepancyError("Missing discrepancy_qty")
    if unit_cost_estimate is None:
        raise GrnDiscrepancyError("Missing unit_cost_estimate_gbp")
    if estimated_credit is None:
        raise GrnDiscrepancyError("Missing estimated_credit_value_gbp")

    occurred_at = _coerce_datetime(payload.get("occurred_at")) or event.occurred_at
    source_system = str(payload.get("source_system") or event.source_system or "").strip() or None

    return GRNDiscrepancy(
        tenant_id=tenant_id,
        site_id=site_id,
        delivery_id=delivery_id,
        supplier_key=supplier_key,
        item_key=item_key,
        po_qty=po_qty,
        received_qty=received_qty,
        discrepancy_qty=discrepancy_qty,
        unit_cost_estimate_gbp=unit_cost_estimate,
        estimated_credit_value_gbp=estimated_credit,
        occurred_at=occurred_at,
        source_record_id=source_record_id,
        source_system=source_system,
    )


def _build_grn_task_query(
    *,
    dataset: str,
    grn_table: str,
    tasks_table: str,
    audit_log_table: str,
    bq: BigQueryAdapter,
) -> str:
    grn = bq.qualified_table(dataset, grn_table)
    tasks = bq.qualified_table(dataset, tasks_table)
    audit_log = bq.qualified_table(dataset, audit_log_table)

    return f"""
WITH discrepancy AS (
  SELECT
    tenant_id,
    site_id,
    delivery_id,
    supplier_key,
    item_key,
    po_qty,
    received_qty,
    discrepancy_qty,
    unit_cost_estimate_gbp,
    estimated_credit_value_gbp,
    occurred_at,
    source_record_id,
    source_system
  FROM {grn}
  WHERE tenant_id = @tenant_id
    AND delivery_id = @delivery_id
    AND item_key = @item_key
)
MERGE {tasks} AS target
USING (
  SELECT
    d.tenant_id AS tenant_id,
    CONCAT(
      'task_',
      TO_HEX(
        SHA256(
          TO_BYTES(
            CONCAT(
              d.tenant_id,
              '|',
              d.delivery_id,
              '|',
              d.item_key,
              '|',
              '{TASK_TYPE_GRN_UNDER_DELIVERY}'
            )
          )
        )
      )
    ) AS task_id,
    d.site_id AS site_id,
    '{TASK_TYPE_GRN_UNDER_DELIVERY}' AS task_type,
    CONCAT('Under-delivery detected: ', d.item_key) AS title,
    CONCAT(
      'Supplier ', d.supplier_key,
      ' delivery ', d.delivery_id,
      ' received ',
      CAST(d.received_qty AS STRING),
      ' of ',
      CAST(d.po_qty AS STRING),
      ' (short ',
      CAST(d.discrepancy_qty AS STRING),
      '). Estimated credit GBP ',
      FORMAT('%.2f', CAST(d.estimated_credit_value_gbp AS FLOAT64)),
      '. Follow up with supplier for credit note.'
    ) AS summary,
    'P1' AS severity,
    'open' AS status,
    'GM' AS assigned_role,
    @now AS created_at,
    NULL AS updated_at,
    NULL AS due_at,
    TO_JSON(
      STRUCT(
        [STRUCT('source_message_id' AS type, d.source_record_id AS uri)] AS evidence_links,
        CAST(d.estimated_credit_value_gbp AS FLOAT64) AS computed_impact_gbp,
        0.8 AS confidence,
        CONCAT(
          'Request credit note for the short-delivered items ',
          'and reconcile on receipt.'
        ) AS recommended_next_step,
        [d.delivery_id, d.item_key, d.source_record_id] AS source_record_ids,
        NULL AS impact_pct_of_sales,
        ['grn_discrepancy'] AS confidence_reason_codes,
        STRUCT(
          CAST(d.occurred_at AS STRING) AS window_start,
          CAST(d.occurred_at AS STRING) AS window_end,
          CAST(d.discrepancy_qty AS FLOAT64) AS discrepancy_qty,
          CAST(d.unit_cost_estimate_gbp AS FLOAT64) AS unit_cost_estimate_gbp
        ) AS calculation_snapshot,
        NULL AS approval_required,
        NULL AS approver_roles
      )
    ) AS evidence_bundle_json,
    NULL AS approval_required,
    NULL AS approver_roles
  FROM discrepancy d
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
      d.tenant_id AS tenant_id,
      CONCAT(
        'task_',
        TO_HEX(
          SHA256(
            TO_BYTES(
              CONCAT(
                d.tenant_id,
                '|',
                d.delivery_id,
                '|',
                d.item_key,
                '|',
                '{TASK_TYPE_GRN_UNDER_DELIVERY}'
              )
            )
          )
        )
      ) AS task_id,
      d.site_id AS site_id,
      '{TASK_TYPE_GRN_UNDER_DELIVERY}' AS task_type,
      CONCAT('Under-delivery detected: ', d.item_key) AS title,
      CONCAT(
        'Supplier ', d.supplier_key,
        ' delivery ', d.delivery_id,
        ' received ',
        CAST(d.received_qty AS STRING),
        ' of ',
        CAST(d.po_qty AS STRING),
        ' (short ',
        CAST(d.discrepancy_qty AS STRING),
        '). Estimated credit GBP ',
        FORMAT('%.2f', CAST(d.estimated_credit_value_gbp AS FLOAT64)),
        '. Follow up with supplier for credit note.'
      ) AS summary,
      'P1' AS severity,
      'open' AS status,
      'GM' AS assigned_role,
      @now AS created_at,
      NULL AS updated_at,
      NULL AS due_at,
      TO_JSON(
        STRUCT(
          [STRUCT('source_message_id' AS type, d.source_record_id AS uri)] AS evidence_links,
          CAST(d.estimated_credit_value_gbp AS FLOAT64) AS computed_impact_gbp,
          0.8 AS confidence,
          CONCAT(
            'Request credit note for the short-delivered items ',
            'and reconcile on receipt.'
          ) AS recommended_next_step,
          [d.delivery_id, d.item_key, d.source_record_id] AS source_record_ids,
          NULL AS impact_pct_of_sales,
          ['grn_discrepancy'] AS confidence_reason_codes,
          STRUCT(
            CAST(d.occurred_at AS STRING) AS window_start,
            CAST(d.occurred_at AS STRING) AS window_end,
            CAST(d.discrepancy_qty AS FLOAT64) AS discrepancy_qty,
            CAST(d.unit_cost_estimate_gbp AS FLOAT64) AS unit_cost_estimate_gbp
          ) AS calculation_snapshot,
          NULL AS approval_required,
          NULL AS approver_roles
        )
      ) AS evidence_bundle_json,
      NULL AS approval_required,
      NULL AS approver_roles
    FROM discrepancy d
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
"""


def _build_grn_credit_note_match_query(
    *,
    dataset: str,
    invoice_headers_table: str,
    invoice_lines_table: str,
    grn_table: str,
    tasks_table: str,
    bq: BigQueryAdapter,
) -> str:
    headers = bq.qualified_table(dataset, invoice_headers_table)
    lines = bq.qualified_table(dataset, invoice_lines_table)
    grn = bq.qualified_table(dataset, grn_table)
    tasks = bq.qualified_table(dataset, tasks_table)

    return f"""
WITH credit_note AS (
  SELECT
    tenant_id,
    invoice_id,
    supplier_key,
    invoice_date,
    gross_total_gbp
  FROM {headers}
  WHERE tenant_id = @tenant_id
    AND invoice_id = @invoice_id
    AND is_credit_note = TRUE
),
line_items AS (
  SELECT
    line.invoice_id,
    line.line_description,
    line.quantity,
    line.unit_price_gbp,
    line.line_total_gbp
  FROM {lines} line
  JOIN credit_note note
    ON note.invoice_id = line.invoice_id
),
matched AS (
  SELECT DISTINCT
    grn.tenant_id,
    grn.delivery_id,
    grn.item_key
  FROM {grn} grn
  JOIN credit_note note
    ON note.tenant_id = grn.tenant_id
   AND note.supplier_key = grn.supplier_key
   AND DATE(note.invoice_date) >= DATE(grn.occurred_at)
   AND DATE(note.invoice_date) <= DATE_ADD(DATE(grn.occurred_at), INTERVAL @match_window_days DAY)
  LEFT JOIN line_items line
    ON line.invoice_id = note.invoice_id
  WHERE (
    (line.line_description IS NOT NULL
      AND LOWER(line.line_description) LIKE CONCAT('%', LOWER(grn.item_key), '%'))
    OR (
      grn.estimated_credit_value_gbp IS NOT NULL
      AND note.gross_total_gbp IS NOT NULL
      AND ABS(
        CAST(note.gross_total_gbp AS FLOAT64)
        - CAST(grn.estimated_credit_value_gbp AS FLOAT64)
      ) <= @amount_tolerance_gbp
    )
    OR (
      grn.estimated_credit_value_gbp IS NOT NULL
      AND line.line_total_gbp IS NOT NULL
      AND ABS(
        CAST(line.line_total_gbp AS FLOAT64)
        - CAST(grn.estimated_credit_value_gbp AS FLOAT64)
      ) <= @amount_tolerance_gbp
    )
    OR (
      line.quantity IS NOT NULL
      AND grn.discrepancy_qty IS NOT NULL
      AND ABS(
        CAST(line.quantity AS FLOAT64)
        - CAST(grn.discrepancy_qty AS FLOAT64)
      ) <= @qty_tolerance
      AND line.unit_price_gbp IS NOT NULL
      AND grn.unit_cost_estimate_gbp IS NOT NULL
      AND ABS(
        CAST(line.unit_price_gbp AS FLOAT64)
        - CAST(grn.unit_cost_estimate_gbp AS FLOAT64)
      ) <= @amount_tolerance_gbp
    )
  )
),
task_updates AS (
  SELECT
    tenant_id,
    CONCAT(
      'task_',
      TO_HEX(
        SHA256(
          TO_BYTES(
            CONCAT(
              tenant_id,
              '|',
              delivery_id,
              '|',
              item_key,
              '|',
              '{TASK_TYPE_GRN_UNDER_DELIVERY}'
            )
          )
        )
      )
    ) AS task_id
  FROM matched
)
UPDATE {tasks}
SET status = 'resolved',
    updated_at = @now
WHERE tenant_id = @tenant_id
  AND task_id IN (SELECT task_id FROM task_updates)
  AND status NOT IN ('resolved', 'dismissed');
"""


def _coerce_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _coerce_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        try:
            return datetime.fromisoformat(stripped.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _hash_string(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
