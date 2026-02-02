from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "0.1"
SchemaVersion = Literal["0.1"]
VatScheme = Literal["standard", "cash_accounting", "flat_rate", "annual"]


class SchemaBase(BaseModel):
    schema_version: SchemaVersion = Field(default=SCHEMA_VERSION)

    model_config = ConfigDict(extra="forbid")


class EvidenceLink(BaseModel):
    type: Literal[
        "gcs_uri",
        "signed_url",
        "xero_link",
        "bq_query_hash",
        "source_message_id",
        "other",
    ]
    uri: str

    model_config = ConfigDict(extra="allow")


class CalculationSnapshot(BaseModel):
    bq_query_hash: str | None = None
    window_start: str | None = None
    window_end: str | None = None
    baseline_method: str | None = None

    model_config = ConfigDict(extra="allow")


class EvidenceBundle(SchemaBase):
    evidence_links: list[EvidenceLink]
    computed_impact_gbp: float
    confidence: float = Field(ge=0, le=1)
    recommended_next_step: str
    source_record_ids: list[str] | None = None
    impact_pct_of_sales: float | None = None
    confidence_reason_codes: list[str] | None = None
    calculation_snapshot: CalculationSnapshot | None = None
    approval_required: bool | None = None
    approver_roles: list[str] | None = None


class EventEnvelope(SchemaBase):
    event_id: str
    event_type: str = Field(min_length=1)
    occurred_at: datetime
    received_at: datetime
    tenant_id: str = Field(min_length=1)
    site_id: str | None
    source_system: str = Field(min_length=1)
    source_record_id: str | None = None
    correlation_id: str | None = None
    idempotency_key: str = Field(min_length=1)
    payload: dict[str, Any]


class Task(SchemaBase):
    task_id: str
    tenant_id: str
    site_id: str | None
    task_type: str
    title: str
    summary: str | None = None
    severity: Literal["P0", "P1", "P2", "P3"]
    status: Literal["open", "in_progress", "blocked", "resolved", "dismissed"]
    assigned_role: str
    due_at: datetime | None = None
    created_at: datetime
    updated_at: datetime | None = None
    approval_required: bool | None = None
    approver_roles: list[str] | None = None
    evidence_bundle: EvidenceBundle


class Alert(SchemaBase):
    alert_id: str
    tenant_id: str
    site_id: str | None
    alert_type: str
    title: str
    summary: str | None = None
    severity: Literal["P0", "P1", "P2", "P3"]
    created_at: datetime
    linked_task_id: str | None = None
    evidence_bundle: EvidenceBundle


class InvoiceHeader(SchemaBase):
    invoice_id: str
    tenant_id: str
    document_id: str
    supplier_key: str
    invoice_number: str
    invoice_date: str
    due_date: str | None = None
    currency: str
    net_total_gbp: float
    vat_total_gbp: float
    gross_total_gbp: float
    is_credit_note: bool
    extraction_confidence: float = Field(ge=0, le=1)
    evidence_gcs_uri: str
    source_system: str | None = None
    source_record_id: str | None = None


class InvoiceLine(SchemaBase):
    tenant_id: str
    invoice_id: str
    line_id: str
    line_description: str
    quantity: float | None = None
    uom: str | None = None
    unit_price_gbp: float | None = None
    line_total_gbp: float
    vat_rate: float | None = None
    category_id: str | None = None
    category_confidence: float | None = Field(default=None, ge=0, le=1)


class StatementInvoiceRef(SchemaBase):
    tenant_id: str
    statement_document_id: str
    statement_line_id: str | None = None
    supplier_key: str
    invoice_number: str
    invoice_date: str | None = None
    invoice_amount_gbp: float
    status_text: str | None = None
    evidence_gcs_uri: str


class GRNDiscrepancy(SchemaBase):
    tenant_id: str
    site_id: str
    delivery_id: str
    supplier_key: str
    item_key: str
    po_qty: float
    received_qty: float
    discrepancy_qty: float
    unit_cost_estimate_gbp: float
    estimated_credit_value_gbp: float
    occurred_at: datetime
    source_record_id: str
    source_system: str | None = None


class ConfidenceThresholds(BaseModel):
    warn: float = Field(ge=0, le=1)
    strong_recommendation: float = Field(ge=0, le=1)

    model_config = ConfigDict(extra="forbid")


class OverheadThresholds(BaseModel):
    baseline_window_days: int
    variance_pct_threshold: float
    impact_floor_pct_sales: float
    impact_floor_gbp: float | None = None

    model_config = ConfigDict(extra="forbid")


class VatConfig(BaseModel):
    scheme: VatScheme | None
    reminder_offsets_days: list[int] | None = None

    model_config = ConfigDict(extra="forbid")

    @property
    def advisory_only(self) -> bool:
        return self.scheme is None


class CashBufferRule(BaseModel):
    mode: Literal["fixed_gbp", "pct_monthly_sales", "pct_weekly_sales"]
    value: float

    model_config = ConfigDict(extra="forbid")


class TenantConfig(SchemaBase):
    config_version: str
    invoice_processing_windows_per_day: int = Field(ge=1, le=24)
    enable_statement_invoice_list_extraction: bool | None = None
    confidence_thresholds: ConfidenceThresholds
    overhead_thresholds: OverheadThresholds
    subscription_owner_notify_floor_pct_sales: float | None = None
    vat: VatConfig
    cash_buffer_rule: CashBufferRule | None = None
    notification_policy: dict[str, Any]

    model_config = ConfigDict(extra="allow")


class ServiceWindow(BaseModel):
    days: list[Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]]
    start: str
    end: str

    model_config = ConfigDict(extra="forbid")


class SiteConfig(SchemaBase):
    site_id: str
    service_windows: list[ServiceWindow]
    covers_source_priority: list[Literal["reservations", "pos"]]
    during_service_p1_allowed_categories: list[str] | None = None

    model_config = ConfigDict(extra="allow")


class VatPeriod(SchemaBase):
    tenant_id: str
    vat_period_id: str
    period_start: str
    period_end: str
    due_date: str
    filing_frequency: str
    scheme: VatScheme | None
    status: str | None = None


class VatSnapshot(SchemaBase):
    tenant_id: str
    vat_period_id: str
    snapshot_source: str
    as_of: datetime
    net_vat_position_gbp: float
    evidence_link: str
    payload_json: dict[str, Any] | None = None
