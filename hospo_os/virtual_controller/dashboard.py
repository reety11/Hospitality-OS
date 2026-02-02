from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Callable, Mapping, Sequence

from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.storage.gcs import GcsClient, InMemoryGcsClient
from hospo_os.virtual_controller.audit_log import write_audit_log_entry
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES
from hospo_os.virtual_controller.document_classification import DOCUMENT_TYPE_STATEMENT
from hospo_os.virtual_controller.documents import generate_virtual_controller_signed_url

DEFAULT_DASHBOARD_PAGE_SIZE = 50
MAX_DASHBOARD_PAGE_SIZE = 200
DEFAULT_SIGNED_URL_TTL_SECONDS = 3600


class VirtualControllerDashboardService:
    def __init__(
        self,
        *,
        bq: BigQueryAdapter,
        gcs: GcsClient,
        effective_config_provider: Callable[[str, str], Mapping[str, Any]] | None = None,
        signed_url_ttl_seconds: int = DEFAULT_SIGNED_URL_TTL_SECONDS,
    ) -> None:
        self._bq = bq
        self._gcs = gcs
        self._effective_config_provider = effective_config_provider
        self._signed_url_ttl_seconds = signed_url_ttl_seconds

    def list_invoices(self, *, tenant_id: str, limit: int | None = None) -> list[dict[str, Any]]:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        sql = _build_invoice_list_query(
            dataset=dataset,
            invoice_headers_table=VIRTUAL_CONTROLLER_TABLES["invoice_headers"].name,
            bq=self._bq,
        )
        params = {"tenant_id": tenant_id, "limit": _clean_limit(limit)}
        return _coerce_rows(self._bq.query_rows(sql, params))

    def list_invoice_lines(
        self,
        *,
        tenant_id: str,
        invoice_id: str,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        sql = _build_invoice_lines_query(
            dataset=dataset,
            invoice_lines_table=VIRTUAL_CONTROLLER_TABLES["invoice_lines"].name,
            bq=self._bq,
        )
        params = {
            "tenant_id": tenant_id,
            "invoice_id": invoice_id,
            "limit": _clean_limit(limit),
        }
        return _coerce_rows(self._bq.query_rows(sql, params))

    def list_statements(self, *, tenant_id: str, limit: int | None = None) -> list[dict[str, Any]]:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        sql = _build_statement_list_query(
            dataset=dataset,
            invoice_documents_table=VIRTUAL_CONTROLLER_TABLES["invoice_documents"].name,
            statement_refs_table=VIRTUAL_CONTROLLER_TABLES["supplier_statement_refs"].name,
            bq=self._bq,
        )
        params = {
            "tenant_id": tenant_id,
            "document_type": DOCUMENT_TYPE_STATEMENT,
            "limit": _clean_limit(limit),
        }
        return _coerce_rows(self._bq.query_rows(sql, params))

    def list_statement_refs(
        self,
        *,
        tenant_id: str,
        statement_document_id: str,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        sql = _build_statement_refs_query(
            dataset=dataset,
            statement_refs_table=VIRTUAL_CONTROLLER_TABLES["supplier_statement_refs"].name,
            bq=self._bq,
        )
        params = {
            "tenant_id": tenant_id,
            "statement_document_id": statement_document_id,
            "limit": _clean_limit(limit),
        }
        return _coerce_rows(self._bq.query_rows(sql, params))

    def list_tasks(
        self,
        *,
        tenant_id: str,
        site_ids: Sequence[str] | None = None,
        statuses: Sequence[str] | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        sql = _build_task_list_query(
            dataset=dataset,
            tasks_table=VIRTUAL_CONTROLLER_TABLES["tasks"].name,
            bq=self._bq,
            filter_sites=bool(site_ids),
            filter_statuses=bool(statuses),
        )
        params = {
            "tenant_id": tenant_id,
            "limit": _clean_limit(limit),
        }
        if site_ids:
            params["site_ids"] = list(site_ids)
        if statuses:
            params["statuses"] = list(statuses)
        return _coerce_rows(self._bq.query_rows(sql, params))

    def list_alerts(
        self,
        *,
        tenant_id: str,
        site_ids: Sequence[str] | None = None,
        severities: Sequence[str] | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        sql = _build_alert_list_query(
            dataset=dataset,
            alerts_table=VIRTUAL_CONTROLLER_TABLES["alerts"].name,
            bq=self._bq,
            filter_sites=bool(site_ids),
            filter_severities=bool(severities),
        )
        params = {
            "tenant_id": tenant_id,
            "limit": _clean_limit(limit),
        }
        if site_ids:
            params["site_ids"] = list(site_ids)
        if severities:
            params["severities"] = list(severities)
        return _coerce_rows(self._bq.query_rows(sql, params))

    def get_task(self, *, tenant_id: str, task_id: str) -> dict[str, Any] | None:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        sql = _build_task_lookup_query(
            dataset=dataset,
            tasks_table=VIRTUAL_CONTROLLER_TABLES["tasks"].name,
            bq=self._bq,
        )
        rows = self._bq.query_rows(sql, {"tenant_id": tenant_id, "task_id": task_id})
        if not rows:
            return None
        return dict(rows[0])

    def update_task_status(
        self,
        *,
        tenant_id: str,
        task_id: str,
        status: str,
        updated_at: datetime,
        approval_required: bool | None = None,
    ) -> None:
        dataset = self._bq.dataset_for_tenant(tenant_id)
        sql = _build_task_update_query(
            dataset=dataset,
            tasks_table=VIRTUAL_CONTROLLER_TABLES["tasks"].name,
            bq=self._bq,
        )
        self._bq.query(
            sql,
            {
                "tenant_id": tenant_id,
                "task_id": task_id,
                "status": status,
                "updated_at": updated_at,
                "approval_required": approval_required,
            },
        )

    def log_task_action(
        self,
        *,
        tenant_id: str,
        task: Mapping[str, Any],
        action_type: str,
        actor_user_id: str,
        actor_roles: Sequence[str] | None,
        status_before: str | None,
        status_after: str | None,
        occurred_at: datetime,
    ) -> str:
        task_id = str(task.get("task_id") or "").strip()
        evidence_bundle = _coerce_json(task.get("evidence_bundle_json"))
        evidence_links = (
            evidence_bundle.get("evidence_links") if isinstance(evidence_bundle, dict) else None
        )
        evidence_refs = evidence_links if isinstance(evidence_links, list) else []
        metadata = {
            "site_id": task.get("site_id"),
            "task_type": task.get("task_type"),
            "assigned_role": task.get("assigned_role"),
            "severity": task.get("severity"),
            "status_before": status_before,
            "status_after": status_after,
        }
        return write_audit_log_entry(
            bq=self._bq,
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            actor_roles=actor_roles,
            action_type=action_type,
            object_type="task",
            object_id=task_id or "unknown",
            occurred_at=occurred_at,
            status="success",
            evidence_refs=evidence_refs,
            metadata=metadata,
        )

    def resolve_effective_config(self, tenant_id: str, site_id: str | None) -> Mapping[str, Any]:
        if not self._effective_config_provider or not site_id:
            return {}
        try:
            return self._effective_config_provider(tenant_id, site_id) or {}
        except Exception:
            return {}

    def signed_url_ttl_seconds(self, config: Mapping[str, Any]) -> int:
        storage = config.get("storage_security") if isinstance(config, Mapping) else None
        ttl_raw = storage.get("signed_url_ttl_seconds") if isinstance(storage, Mapping) else None
        ttl_seconds = _safe_int(ttl_raw, self._signed_url_ttl_seconds)
        return ttl_seconds

    def signed_url(self, gs_uri: str, ttl_seconds: int) -> str:
        return generate_virtual_controller_signed_url(
            gcs=self._gcs,
            gs_uri=gs_uri,
            ttl_seconds=ttl_seconds,
        )


def build_default_dashboard_service() -> VirtualControllerDashboardService:
    gcs = InMemoryGcsClient()
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    return VirtualControllerDashboardService(bq=bq, gcs=gcs)


def scrub_evidence_bundle(
    bundle: Mapping[str, Any] | None,
    *,
    allow_financial: bool,
    signed_url_provider: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    if not bundle:
        return {}
    if not isinstance(bundle, Mapping):
        return {}
    evidence_links = bundle.get("evidence_links")
    if not isinstance(evidence_links, list):
        return dict(bundle)
    cleaned_links: list[dict[str, Any]] = []
    for link in evidence_links:
        if not isinstance(link, Mapping):
            continue
        link_type = str(link.get("type") or "").strip()
        uri = str(link.get("uri") or "").strip()
        if not link_type or not uri:
            continue
        if link_type in {"gcs_uri", "signed_url"}:
            if not allow_financial:
                continue
            cleaned_links.append({"type": link_type, "uri": uri})
            if link_type == "gcs_uri" and signed_url_provider is not None:
                cleaned_links.append({"type": "signed_url", "uri": signed_url_provider(uri)})
            continue
        cleaned_links.append({"type": link_type, "uri": uri})
    updated = dict(bundle)
    updated["evidence_links"] = cleaned_links
    return updated


def apply_document_access(
    record: Mapping[str, Any],
    *,
    gcs_field: str,
    allow_financial: bool,
    signed_url_provider: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    updated = dict(record)
    gcs_uri = updated.get(gcs_field)
    if not allow_financial:
        if gcs_field in updated:
            updated[gcs_field] = None
        updated.pop("evidence_signed_url", None)
        return updated
    if isinstance(gcs_uri, str) and gcs_uri.strip() and signed_url_provider is not None:
        updated["evidence_signed_url"] = signed_url_provider(gcs_uri)
    return updated


def coerce_task_row(row: Mapping[str, Any]) -> dict[str, Any]:
    payload = dict(row)
    evidence = _coerce_json(payload.pop("evidence_bundle_json", None))
    payload["evidence_bundle"] = evidence
    payload["approver_roles"] = _coerce_list(payload.get("approver_roles"))
    return payload


def coerce_alert_row(row: Mapping[str, Any]) -> dict[str, Any]:
    payload = dict(row)
    evidence = _coerce_json(payload.pop("evidence_bundle_json", None))
    payload["evidence_bundle"] = evidence
    return payload


def _build_invoice_list_query(
    *,
    dataset: str,
    invoice_headers_table: str,
    bq: BigQueryAdapter,
) -> str:
    headers = bq.qualified_table(dataset, invoice_headers_table)
    return f"""
SELECT
  invoice_id,
  tenant_id,
  document_id,
  supplier_key,
  invoice_number,
  invoice_date,
  due_date,
  currency,
  net_total_gbp,
  vat_total_gbp,
  gross_total_gbp,
  is_credit_note,
  extraction_confidence,
  evidence_gcs_uri,
  source_system,
  source_record_id
FROM {headers}
WHERE tenant_id = @tenant_id
ORDER BY invoice_date DESC
LIMIT @limit;
"""


def _build_invoice_lines_query(
    *,
    dataset: str,
    invoice_lines_table: str,
    bq: BigQueryAdapter,
) -> str:
    lines = bq.qualified_table(dataset, invoice_lines_table)
    return f"""
SELECT
  tenant_id,
  invoice_id,
  line_id,
  line_description,
  line_total_gbp,
  vat_rate,
  quantity,
  unit_price_gbp,
  uom,
  category_id,
  category_confidence
FROM {lines}
WHERE tenant_id = @tenant_id
  AND invoice_id = @invoice_id
ORDER BY line_id ASC
LIMIT @limit;
"""


def _build_statement_list_query(
    *,
    dataset: str,
    invoice_documents_table: str,
    statement_refs_table: str,
    bq: BigQueryAdapter,
) -> str:
    documents = bq.qualified_table(dataset, invoice_documents_table)
    refs = bq.qualified_table(dataset, statement_refs_table)
    return f"""
WITH statement_docs AS (
  SELECT
    document_id,
    gcs_uri,
    received_at,
    processing_status,
    classification_confidence,
    file_type
  FROM {documents}
  WHERE tenant_id = @tenant_id
    AND document_type = @document_type
),
ref_summary AS (
  SELECT
    statement_document_id,
    ANY_VALUE(supplier_key) AS supplier_key,
    COUNT(*) AS ref_count,
    SUM(invoice_amount_gbp) AS total_amount_gbp
  FROM {refs}
  WHERE tenant_id = @tenant_id
  GROUP BY statement_document_id
)
SELECT
  docs.document_id AS statement_document_id,
  docs.gcs_uri,
  docs.received_at,
  docs.processing_status,
  docs.classification_confidence,
  docs.file_type,
  summary.supplier_key,
  summary.ref_count,
  summary.total_amount_gbp
FROM statement_docs AS docs
LEFT JOIN ref_summary AS summary
  ON summary.statement_document_id = docs.document_id
ORDER BY docs.received_at DESC
LIMIT @limit;
"""


def _build_statement_refs_query(
    *,
    dataset: str,
    statement_refs_table: str,
    bq: BigQueryAdapter,
) -> str:
    refs = bq.qualified_table(dataset, statement_refs_table)
    return f"""
SELECT
  tenant_id,
  statement_document_id,
  statement_line_id,
  supplier_key,
  invoice_number,
  invoice_date,
  invoice_amount_gbp,
  status_text,
  evidence_gcs_uri,
  matched_invoice_id
FROM {refs}
WHERE tenant_id = @tenant_id
  AND statement_document_id = @statement_document_id
ORDER BY invoice_date DESC
LIMIT @limit;
"""


def _build_task_list_query(
    *,
    dataset: str,
    tasks_table: str,
    bq: BigQueryAdapter,
    filter_sites: bool,
    filter_statuses: bool,
) -> str:
    tasks = bq.qualified_table(dataset, tasks_table)
    filters = ["tenant_id = @tenant_id"]
    if filter_sites:
        filters.append("site_id IN UNNEST(@site_ids)")
    if filter_statuses:
        filters.append("status IN UNNEST(@statuses)")
    where_clause = " AND ".join(filters)
    return f"""
SELECT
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
FROM {tasks}
WHERE {where_clause}
ORDER BY created_at DESC
LIMIT @limit;
"""


def _build_alert_list_query(
    *,
    dataset: str,
    alerts_table: str,
    bq: BigQueryAdapter,
    filter_sites: bool,
    filter_severities: bool,
) -> str:
    alerts = bq.qualified_table(dataset, alerts_table)
    filters = ["tenant_id = @tenant_id"]
    if filter_sites:
        filters.append("site_id IN UNNEST(@site_ids)")
    if filter_severities:
        filters.append("severity IN UNNEST(@severities)")
    where_clause = " AND ".join(filters)
    return f"""
SELECT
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
FROM {alerts}
WHERE {where_clause}
ORDER BY created_at DESC
LIMIT @limit;
"""


def _build_task_lookup_query(*, dataset: str, tasks_table: str, bq: BigQueryAdapter) -> str:
    tasks = bq.qualified_table(dataset, tasks_table)
    return f"""
SELECT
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
FROM {tasks}
WHERE tenant_id = @tenant_id
  AND task_id = @task_id
LIMIT 1;
"""


def _build_task_update_query(*, dataset: str, tasks_table: str, bq: BigQueryAdapter) -> str:
    tasks = bq.qualified_table(dataset, tasks_table)
    return f"""
UPDATE {tasks}
SET
  status = @status,
  updated_at = @updated_at,
  approval_required = IF(@approval_required IS NULL, approval_required, @approval_required)
WHERE tenant_id = @tenant_id
  AND task_id = @task_id;
"""


def _clean_limit(limit: int | None) -> int:
    if isinstance(limit, int) and limit > 0:
        return min(limit, MAX_DASHBOARD_PAGE_SIZE)
    return DEFAULT_DASHBOARD_PAGE_SIZE


def _coerce_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]


def _coerce_json(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
        if isinstance(parsed, dict):
            return parsed
    return {}


def _coerce_list(value: Any) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, list):
        return [str(item) for item in value if isinstance(item, (str, int, float))]
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return None
        if isinstance(parsed, list):
            return [str(item) for item in parsed if isinstance(item, (str, int, float))]
    return None


def _safe_int(value: Any, default: int) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value)
    return default


__all__ = [
    "VirtualControllerDashboardService",
    "build_default_dashboard_service",
    "apply_document_access",
    "scrub_evidence_bundle",
    "coerce_task_row",
    "coerce_alert_row",
    "DEFAULT_DASHBOARD_PAGE_SIZE",
    "MAX_DASHBOARD_PAGE_SIZE",
]
