from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from uuid import uuid4

from hospo_os.config.loader import resolve_schema
from hospo_os.event_log import EventLogEntry, EventLogStore
from hospo_os.llm.gemini import LlmClient, LlmClientError
from hospo_os.llm.validator import LlmValidationError, validate_with_repair
from hospo_os.org_memory.chunking import ExtractionError, extract_text_from_bytes
from hospo_os.storage import BigQueryAdapter
from hospo_os.virtual_controller.audit_log import write_audit_log_entry
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES
from hospo_os.virtual_controller.document_classification import DOCUMENT_TYPE_STATEMENT
from hospo_os.virtual_controller.documents import VirtualControllerDocumentStore
from hospo_os.virtual_controller.line_categorization import (
    DEFAULT_OVERRIDE_STORE,
    LineCategoryPrediction,
    OverrideAwareLineCategorizer,
)
from hospo_os.virtual_controller.schemas import (
    EventEnvelope,
    EvidenceBundle,
    EvidenceLink,
    InvoiceHeader,
    InvoiceLine,
    Task,
)

DEFAULT_PROCESSING_SOURCE = "virtual_controller"
DEFAULT_DOCUMENT_AI_SOURCE = "document_ai_invoice_parser"
DEFAULT_GEMINI_SOURCE = "gemini_invoice_extract"

SCHEMA_PATH = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "schemas"
    / "virtual_controller_invoice_extract.schema.json"
)


class InvoiceExtractionError(RuntimeError):
    pass


@dataclass(frozen=True)
class ExtractedInvoiceLine:
    line_description: str
    line_total_gbp: float
    quantity: float | None = None
    uom: str | None = None
    unit_price_gbp: float | None = None
    vat_rate: float | None = None


@dataclass(frozen=True)
class ExtractedInvoice:
    supplier_key: str
    invoice_number: str
    invoice_date: str
    due_date: str | None
    currency: str
    net_total_gbp: float
    vat_total_gbp: float
    gross_total_gbp: float
    is_credit_note: bool
    extraction_confidence: float
    lines: tuple[ExtractedInvoiceLine, ...]
    source_system: str
    source_record_id: str | None = None


@dataclass(frozen=True)
class InvoiceDocumentInput:
    tenant_id: str
    document_id: str
    gcs_uri: str
    file_name: str
    content_type: str
    document_bytes: bytes | None = None
    document_text: str | None = None


class DocumentAiInvoiceParser:
    def parse(self, document: InvoiceDocumentInput) -> ExtractedInvoice | None:
        raise NotImplementedError


class InMemoryDocumentAiInvoiceParser(DocumentAiInvoiceParser):
    def __init__(self, results: dict[str, ExtractedInvoice]) -> None:
        self._results = dict(results)

    def parse(self, document: InvoiceDocumentInput) -> ExtractedInvoice | None:
        return self._results.get(document.document_id)


@dataclass(frozen=True)
class GeminiInvoiceExtractor:
    llm_client: LlmClient
    schema: dict[str, Any] | None = None
    max_output_tokens: int = 900
    max_json_repair_attempts: int = 2

    def extract(
        self,
        *,
        document_text: str,
        file_name: str | None,
        document_type: str | None,
    ) -> ExtractedInvoice | None:
        schema = self.schema or load_invoice_extraction_schema()
        prompt = _build_llm_prompt(
            document_text=document_text,
            file_name=file_name,
            document_type=document_type,
        )

        def call_llm(prompt_text: str) -> str:
            response = self.llm_client.generate(
                prompt_text,
                max_output_tokens=self.max_output_tokens,
            )
            return response.output_text

        def repair_fn(raw: str, error: str) -> str:
            repair_prompt = _build_llm_repair_prompt(raw, error)
            return call_llm(repair_prompt)

        try:
            output = call_llm(prompt)
            validation = validate_with_repair(
                output,
                schema,
                self.max_json_repair_attempts,
                repair_fn=repair_fn,
            )
        except (LlmClientError, LlmValidationError, json.JSONDecodeError):
            return None

        payload = validation.payload
        return _extracted_invoice_from_payload(payload, source_system=DEFAULT_GEMINI_SOURCE)


@dataclass(frozen=True)
class InvoiceExtractionSettings:
    min_confidence: float = 0.7
    amount_tolerance_gbp: float = 0.02
    amount_tolerance_pct: float = 0.005
    max_vat_rate: float = 0.3
    require_line_items: bool = True


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    message: str


@dataclass(frozen=True)
class InvoiceExtractionOutcome:
    status: str
    invoice_id: str | None
    task_id: str | None
    issues: tuple[ValidationIssue, ...]
    confidence: float


class InvoiceExtractionPipeline:
    def __init__(
        self,
        *,
        bq: BigQueryAdapter,
        document_store: VirtualControllerDocumentStore,
        event_store: EventLogStore | None = None,
        document_ai: DocumentAiInvoiceParser | None = None,
        gemini: GeminiInvoiceExtractor | None = None,
        settings: InvoiceExtractionSettings | None = None,
        line_categorizer: OverrideAwareLineCategorizer | None = None,
    ) -> None:
        self._bq = bq
        self._document_store = document_store
        self._event_store = event_store
        self._document_ai = document_ai
        self._gemini = gemini
        self._settings = settings or InvoiceExtractionSettings()
        self._line_categorizer = line_categorizer or OverrideAwareLineCategorizer(
            override_store=DEFAULT_OVERRIDE_STORE
        )

    def extract(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        document_id: str,
        document_type: str | None,
        document_bytes: bytes | None = None,
        document_text: str | None = None,
        correlation_id: str | None = None,
        now: datetime | None = None,
    ) -> InvoiceExtractionOutcome:
        cleaned_tenant = tenant_id.strip()
        if not cleaned_tenant:
            raise InvoiceExtractionError("Missing tenant_id")
        cleaned_document = document_id.strip()
        if not cleaned_document:
            raise InvoiceExtractionError("Missing document_id")

        record = self._document_store.get(cleaned_tenant, cleaned_document)
        if document_type == DOCUMENT_TYPE_STATEMENT:
            issues = (
                ValidationIssue(
                    code="statement_document",
                    message="Supplier statements are excluded from spend calculations",
                ),
            )
            self._log_extraction_outcome(
                tenant_id=cleaned_tenant,
                site_id=site_id,
                document_id=cleaned_document,
                gcs_uri=record.gcs_uri,
                document_type=document_type,
                status="skipped",
                invoice_id=None,
                task_id=None,
                issues=issues,
                confidence=0.0,
                source_system=None,
                occurred_at=now or datetime.now(timezone.utc),
            )
            return InvoiceExtractionOutcome(
                status="skipped",
                invoice_id=None,
                task_id=None,
                issues=issues,
                confidence=0.0,
            )

        timestamp = now or datetime.now(timezone.utc)
        input_payload = InvoiceDocumentInput(
            tenant_id=cleaned_tenant,
            document_id=cleaned_document,
            gcs_uri=record.gcs_uri,
            file_name=record.file_name,
            content_type=record.content_type,
            document_bytes=document_bytes,
            document_text=document_text,
        )

        extraction = None
        if self._document_ai is not None:
            extraction = self._document_ai.parse(input_payload)

        if extraction is None and self._gemini is not None:
            text = document_text or _extract_text(input_payload, document_bytes)
            if text:
                extraction = self._gemini.extract(
                    document_text=text,
                    file_name=record.file_name,
                    document_type=document_type,
                )

        if extraction is None:
            issues = (ValidationIssue(code="extraction_failed", message="No extraction output"),)
            task = self._create_review_task(
                tenant_id=cleaned_tenant,
                site_id=site_id,
                document_id=cleaned_document,
                gcs_uri=record.gcs_uri,
                confidence=0.0,
                issues=issues,
                now=timestamp,
            )
            self._log_extraction_outcome(
                tenant_id=cleaned_tenant,
                site_id=site_id,
                document_id=cleaned_document,
                gcs_uri=record.gcs_uri,
                document_type=document_type,
                status="review_needed",
                invoice_id=None,
                task_id=task.task_id,
                issues=issues,
                confidence=0.0,
                source_system=None,
                occurred_at=timestamp,
            )
            return InvoiceExtractionOutcome(
                status="review_needed",
                invoice_id=None,
                task_id=task.task_id,
                issues=issues,
                confidence=0.0,
            )

        extraction = _apply_document_type(extraction, document_type)
        issues = _validate_extraction(extraction, self._settings)
        if issues:
            task = self._create_review_task(
                tenant_id=cleaned_tenant,
                site_id=site_id,
                document_id=cleaned_document,
                gcs_uri=record.gcs_uri,
                confidence=extraction.extraction_confidence,
                issues=issues,
                now=timestamp,
            )
            self._log_extraction_outcome(
                tenant_id=cleaned_tenant,
                site_id=site_id,
                document_id=cleaned_document,
                gcs_uri=record.gcs_uri,
                document_type=document_type,
                status="review_needed",
                invoice_id=None,
                task_id=task.task_id,
                issues=issues,
                confidence=extraction.extraction_confidence,
                source_system=extraction.source_system,
                occurred_at=timestamp,
            )
            return InvoiceExtractionOutcome(
                status="review_needed",
                invoice_id=None,
                task_id=task.task_id,
                issues=issues,
                confidence=extraction.extraction_confidence,
            )

        invoice_id = build_invoice_id(
            tenant_id=cleaned_tenant,
            document_id=cleaned_document,
            invoice_number=extraction.invoice_number,
        )
        header = _build_invoice_header(
            extraction=extraction,
            invoice_id=invoice_id,
            tenant_id=cleaned_tenant,
            document_id=cleaned_document,
            evidence_gcs_uri=record.gcs_uri,
        )
        lines, predictions = _build_invoice_lines(
            extraction=extraction,
            invoice_id=invoice_id,
            tenant_id=cleaned_tenant,
            line_categorizer=self._line_categorizer,
            created_at=timestamp,
        )
        dataset = self._bq.dataset_for_tenant(cleaned_tenant)
        self._write_invoice_header(dataset=dataset, header=header)
        self._write_invoice_lines(
            dataset=dataset,
            document_id=cleaned_document,
            invoice_id=invoice_id,
            lines=lines,
        )
        self._write_category_predictions(dataset=dataset, predictions=predictions)
        envelope = _build_invoice_processed_event(
            tenant_id=cleaned_tenant,
            site_id=site_id,
            invoice_id=invoice_id,
            document_id=cleaned_document,
            extraction=extraction,
            correlation_id=correlation_id,
            occurred_at=timestamp,
            received_at=timestamp,
        )
        self._record_event(envelope)
        self._log_extraction_outcome(
            tenant_id=cleaned_tenant,
            site_id=site_id,
            document_id=cleaned_document,
            gcs_uri=record.gcs_uri,
            document_type=document_type,
            status="processed",
            invoice_id=invoice_id,
            task_id=None,
            issues=(),
            confidence=extraction.extraction_confidence,
            source_system=extraction.source_system,
            occurred_at=timestamp,
        )
        return InvoiceExtractionOutcome(
            status="processed",
            invoice_id=invoice_id,
            task_id=None,
            issues=(),
            confidence=extraction.extraction_confidence,
        )

    def _create_review_task(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        document_id: str,
        gcs_uri: str,
        confidence: float,
        issues: Iterable[ValidationIssue],
        now: datetime,
    ) -> Task:
        evidence_links = [EvidenceLink(type="gcs_uri", uri=gcs_uri)]
        issue_list = list(issues)
        summary = "; ".join(issue.message for issue in issue_list) or (
            "Invoice extraction requires review"
        )
        bundle = EvidenceBundle(
            evidence_links=evidence_links,
            computed_impact_gbp=0.0,
            confidence=max(0.0, min(1.0, confidence)),
            recommended_next_step="Review invoice extraction for accuracy",
            source_record_ids=[document_id],
            confidence_reason_codes=[issue.code for issue in issue_list] or None,
        )
        task = Task(
            task_id=str(uuid4()),
            tenant_id=tenant_id,
            site_id=site_id,
            task_type="invoice.extraction.review_needed",
            title="Invoice extraction needs review",
            summary=summary,
            severity="P2",
            status="open",
            assigned_role="Finance",
            due_at=None,
            created_at=now,
            updated_at=None,
            approval_required=None,
            approver_roles=None,
            evidence_bundle=bundle,
        )
        dataset = self._bq.dataset_for_tenant(tenant_id)
        self._write_task(dataset=dataset, task=task)
        self._log_task_created(task=task)
        return task

    def _write_invoice_header(self, *, dataset: str, header: InvoiceHeader) -> None:
        table = VIRTUAL_CONTROLLER_TABLES["invoice_headers"]
        row = header.model_dump(mode="json", exclude_none=True)
        self._bq.upsert(table, dataset, row)

    def _write_invoice_lines(
        self,
        *,
        dataset: str,
        document_id: str,
        invoice_id: str,
        lines: tuple[InvoiceLine, ...],
    ) -> None:
        table = VIRTUAL_CONTROLLER_TABLES["invoice_lines"]
        for line in lines:
            row = line.model_dump(mode="json", exclude_none=True)
            row["document_id"] = document_id
            row["invoice_id"] = invoice_id
            self._bq.upsert(table, dataset, row)

    def _write_category_predictions(
        self,
        *,
        dataset: str,
        predictions: tuple[dict[str, Any], ...],
    ) -> None:
        if not predictions:
            return
        table = VIRTUAL_CONTROLLER_TABLES["category_predictions"]
        for prediction in predictions:
            row = dict(prediction)
            self._bq.upsert(table, dataset, row)

    def _write_task(self, *, dataset: str, task: Task) -> None:
        table = VIRTUAL_CONTROLLER_TABLES["tasks"]
        row = {
            "tenant_id": task.tenant_id,
            "task_id": task.task_id,
            "site_id": task.site_id,
            "task_type": task.task_type,
            "title": task.title,
            "summary": task.summary,
            "severity": task.severity,
            "status": task.status,
            "assigned_role": task.assigned_role,
            "created_at": task.created_at,
            "updated_at": task.updated_at,
            "due_at": task.due_at,
            "evidence_bundle_json": task.evidence_bundle.model_dump(mode="json", exclude_none=True),
            "approval_required": task.approval_required,
            "approver_roles": task.approver_roles,
        }
        self._bq.upsert(table, dataset, row)

    def _record_event(self, envelope: EventEnvelope) -> None:
        if not self._event_store:
            return
        entry = EventLogEntry(
            event_id=envelope.event_id,
            event_type=envelope.event_type,
            occurred_at=envelope.occurred_at,
            received_at=envelope.received_at,
            tenant_id=envelope.tenant_id,
            site_id=envelope.site_id,
            source_system=envelope.source_system,
            source_record_id=envelope.source_record_id,
            correlation_id=envelope.correlation_id,
            idempotency_key=envelope.idempotency_key,
            payload=envelope.payload,
        )
        self._event_store.record(entry)

    def _log_task_created(self, *, task: Task) -> None:
        evidence_refs = [
            {"type": link.type, "uri": link.uri} for link in task.evidence_bundle.evidence_links
        ]
        metadata = {
            "task_type": task.task_type,
            "assigned_role": task.assigned_role,
            "severity": task.severity,
            "status": task.status,
            "document_id": task.evidence_bundle.source_record_ids[0]
            if task.evidence_bundle.source_record_ids
            else None,
        }
        write_audit_log_entry(
            bq=self._bq,
            tenant_id=task.tenant_id,
            actor_user_id="system",
            actor_roles=["system"],
            action_type="task.created",
            object_type="task",
            object_id=task.task_id,
            occurred_at=task.created_at,
            status="success",
            evidence_refs=evidence_refs,
            metadata=metadata,
        )

    def _log_extraction_outcome(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        document_id: str,
        gcs_uri: str,
        document_type: str | None,
        status: str,
        invoice_id: str | None,
        task_id: str | None,
        issues: Iterable[ValidationIssue],
        confidence: float,
        source_system: str | None,
        occurred_at: datetime,
    ) -> None:
        issue_payload = [{"code": issue.code, "message": issue.message} for issue in issues]
        metadata = {
            "site_id": site_id,
            "document_id": document_id,
            "document_type": document_type,
            "invoice_id": invoice_id,
            "task_id": task_id,
            "issues": issue_payload,
            "confidence": confidence,
            "source_system": source_system,
        }
        evidence_refs = [{"type": "gcs_uri", "uri": gcs_uri}]
        write_audit_log_entry(
            bq=self._bq,
            tenant_id=tenant_id,
            actor_user_id="system",
            actor_roles=["system"],
            action_type="invoice.extraction.outcome",
            object_type="invoice_document",
            object_id=document_id,
            occurred_at=occurred_at,
            status=status,
            evidence_refs=evidence_refs,
            metadata=metadata,
        )


def load_invoice_extraction_schema() -> dict[str, Any]:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return resolve_schema(schema, SCHEMA_PATH.parent)


def build_invoice_id(*, tenant_id: str, document_id: str, invoice_number: str) -> str:
    seed = f"{tenant_id}|{document_id}|{invoice_number}"
    return f"inv_{_hash_string(seed)}"


def build_line_id(*, invoice_id: str, index: int, description: str) -> str:
    seed = f"{invoice_id}|{index}|{description}"
    return f"line_{_hash_string(seed)}"


def _build_invoice_header(
    *,
    extraction: ExtractedInvoice,
    invoice_id: str,
    tenant_id: str,
    document_id: str,
    evidence_gcs_uri: str,
) -> InvoiceHeader:
    return InvoiceHeader(
        invoice_id=invoice_id,
        tenant_id=tenant_id,
        document_id=document_id,
        supplier_key=extraction.supplier_key,
        invoice_number=extraction.invoice_number,
        invoice_date=extraction.invoice_date,
        due_date=extraction.due_date,
        currency=extraction.currency,
        net_total_gbp=extraction.net_total_gbp,
        vat_total_gbp=extraction.vat_total_gbp,
        gross_total_gbp=extraction.gross_total_gbp,
        is_credit_note=extraction.is_credit_note,
        extraction_confidence=extraction.extraction_confidence,
        evidence_gcs_uri=evidence_gcs_uri,
        source_system=extraction.source_system,
        source_record_id=extraction.source_record_id,
    )


def _build_invoice_lines(
    *,
    extraction: ExtractedInvoice,
    invoice_id: str,
    tenant_id: str,
    line_categorizer: OverrideAwareLineCategorizer | None = None,
    created_at: datetime | None = None,
) -> tuple[tuple[InvoiceLine, ...], tuple[dict[str, Any], ...]]:
    lines: list[InvoiceLine] = []
    predictions: list[dict[str, Any]] = []
    for index, line in enumerate(extraction.lines, start=1):
        line_id = build_line_id(
            invoice_id=invoice_id,
            index=index,
            description=line.line_description,
        )
        invoice_line = InvoiceLine(
            tenant_id=tenant_id,
            invoice_id=invoice_id,
            line_id=line_id,
            line_description=line.line_description,
            quantity=line.quantity,
            uom=line.uom,
            unit_price_gbp=line.unit_price_gbp,
            line_total_gbp=line.line_total_gbp,
            vat_rate=line.vat_rate,
            category_id=None,
            category_confidence=None,
        )
        if line_categorizer is not None:
            prediction = line_categorizer.predict_line(
                tenant_id=tenant_id,
                supplier_key=extraction.supplier_key,
                line_description=line.line_description,
            )
            invoice_line = invoice_line.model_copy(
                update={
                    "category_id": prediction.category_id,
                    "category_confidence": prediction.confidence,
                }
            )
            predictions.append(
                _build_prediction_row(
                    tenant_id=tenant_id,
                    invoice_id=invoice_id,
                    line_id=line_id,
                    prediction=prediction,
                    created_at=created_at,
                )
            )
        lines.append(invoice_line)
    return tuple(lines), tuple(predictions)


def _build_prediction_row(
    *,
    tenant_id: str,
    invoice_id: str,
    line_id: str,
    prediction: LineCategoryPrediction,
    created_at: datetime | None,
) -> dict[str, Any]:
    return {
        "tenant_id": tenant_id,
        "invoice_id": invoice_id,
        "line_id": line_id,
        "predictor_version": prediction.predictor_version,
        "category_id": prediction.category_id,
        "confidence": prediction.confidence,
        "predictor": prediction.predictor,
        "created_at": created_at or datetime.now(timezone.utc),
        "reason_codes": list(prediction.reason_codes) if prediction.reason_codes else None,
    }


def _build_invoice_processed_event(
    *,
    tenant_id: str,
    site_id: str | None,
    invoice_id: str,
    document_id: str,
    extraction: ExtractedInvoice,
    correlation_id: str | None,
    occurred_at: datetime,
    received_at: datetime,
) -> EventEnvelope:
    idempotency_key = f"{tenant_id}|{document_id}|{invoice_id}|invoice.processed"
    payload = {
        "invoice_id": invoice_id,
        "document_id": document_id,
        "supplier_key": extraction.supplier_key,
        "invoice_number": extraction.invoice_number,
        "invoice_date": extraction.invoice_date,
        "currency": extraction.currency,
        "net_total_gbp": extraction.net_total_gbp,
        "vat_total_gbp": extraction.vat_total_gbp,
        "gross_total_gbp": extraction.gross_total_gbp,
        "line_count": len(extraction.lines),
        "is_credit_note": extraction.is_credit_note,
        "extraction_confidence": extraction.extraction_confidence,
        "source_system": extraction.source_system,
    }
    return EventEnvelope(
        event_id=f"evt_{_hash_string(idempotency_key)}",
        event_type="invoice.processed",
        occurred_at=occurred_at,
        received_at=received_at,
        tenant_id=tenant_id,
        site_id=site_id,
        source_system=DEFAULT_PROCESSING_SOURCE,
        source_record_id=document_id,
        correlation_id=correlation_id,
        idempotency_key=idempotency_key,
        payload=payload,
    )


def _extract_text(document: InvoiceDocumentInput, document_bytes: bytes | None) -> str | None:
    if document.document_text:
        return document.document_text
    data = document_bytes or document.document_bytes
    if not data:
        return None
    try:
        return extract_text_from_bytes(
            data,
            content_type=document.content_type,
            file_name=document.file_name,
        )
    except ExtractionError:
        return None


def _validate_extraction(
    extraction: ExtractedInvoice,
    settings: InvoiceExtractionSettings,
) -> tuple[ValidationIssue, ...]:
    issues: list[ValidationIssue] = []

    net_total = extraction.net_total_gbp
    vat_total = extraction.vat_total_gbp
    gross_total = extraction.gross_total_gbp
    net_plus_vat = net_total + vat_total
    if not _amounts_close(net_plus_vat, gross_total, settings):
        issues.append(
            ValidationIssue(
                code="totals_mismatch",
                message=(f"Totals mismatch: net+vat={net_plus_vat:.2f} gross={gross_total:.2f}"),
            )
        )

    line_sum = sum(line.line_total_gbp for line in extraction.lines)
    if settings.require_line_items and not extraction.lines:
        issues.append(ValidationIssue(code="missing_lines", message="No line items extracted"))
    elif extraction.lines and not _amounts_close(line_sum, net_total, settings):
        issues.append(
            ValidationIssue(
                code="line_total_mismatch",
                message=(f"Line totals mismatch: lines_sum={line_sum:.2f} net={net_total:.2f}"),
            )
        )

    vat_issue = _vat_issue(net_total, vat_total, settings)
    if vat_issue is not None:
        issues.append(vat_issue)

    if extraction.extraction_confidence < settings.min_confidence:
        issues.append(
            ValidationIssue(
                code="low_confidence",
                message=f"Low confidence: {extraction.extraction_confidence:.2f}",
            )
        )

    return tuple(issues)


def _vat_issue(
    net_total: float,
    vat_total: float,
    settings: InvoiceExtractionSettings,
) -> ValidationIssue | None:
    if abs(vat_total) <= settings.amount_tolerance_gbp:
        return None
    if abs(net_total) <= settings.amount_tolerance_gbp:
        return ValidationIssue(code="vat_implausible", message="VAT present with zero net")
    vat_rate = abs(vat_total / net_total)
    if vat_rate > settings.max_vat_rate:
        return ValidationIssue(
            code="vat_implausible",
            message=f"VAT rate implausible: {vat_rate:.2f}",
        )
    return None


def _amounts_close(a: float, b: float, settings: InvoiceExtractionSettings) -> bool:
    tolerance = settings.amount_tolerance_gbp
    rel = settings.amount_tolerance_pct * max(abs(a), abs(b), 1.0)
    return abs(a - b) <= max(tolerance, rel)


def _apply_document_type(
    extraction: ExtractedInvoice,
    document_type: str | None,
) -> ExtractedInvoice:
    if document_type == "credit_note" and not extraction.is_credit_note:
        return ExtractedInvoice(
            supplier_key=extraction.supplier_key,
            invoice_number=extraction.invoice_number,
            invoice_date=extraction.invoice_date,
            due_date=extraction.due_date,
            currency=extraction.currency,
            net_total_gbp=extraction.net_total_gbp,
            vat_total_gbp=extraction.vat_total_gbp,
            gross_total_gbp=extraction.gross_total_gbp,
            is_credit_note=True,
            extraction_confidence=extraction.extraction_confidence,
            lines=extraction.lines,
            source_system=extraction.source_system,
            source_record_id=extraction.source_record_id,
        )
    return extraction


def _extracted_invoice_from_payload(
    payload: dict[str, Any], *, source_system: str
) -> ExtractedInvoice:
    lines_payload = payload.get("lines") or []
    lines: list[ExtractedInvoiceLine] = []
    for raw in lines_payload:
        if not isinstance(raw, dict):
            continue
        lines.append(
            ExtractedInvoiceLine(
                line_description=str(raw.get("line_description") or "").strip(),
                line_total_gbp=_to_float(raw.get("line_total_gbp")),
                quantity=_optional_float(raw.get("quantity")),
                uom=_optional_text(raw.get("uom")),
                unit_price_gbp=_optional_float(raw.get("unit_price_gbp")),
                vat_rate=_optional_float(raw.get("vat_rate")),
            )
        )
    return ExtractedInvoice(
        supplier_key=str(payload.get("supplier_key") or "").strip(),
        invoice_number=str(payload.get("invoice_number") or "").strip(),
        invoice_date=str(payload.get("invoice_date") or "").strip(),
        due_date=_optional_text(payload.get("due_date")),
        currency=str(payload.get("currency") or "").strip(),
        net_total_gbp=_to_float(payload.get("net_total_gbp")),
        vat_total_gbp=_to_float(payload.get("vat_total_gbp")),
        gross_total_gbp=_to_float(payload.get("gross_total_gbp")),
        is_credit_note=bool(payload.get("is_credit_note")),
        extraction_confidence=_coerce_confidence(payload.get("extraction_confidence")),
        lines=tuple(lines),
        source_system=source_system,
        source_record_id=None,
    )


def _build_llm_prompt(
    *,
    document_text: str,
    file_name: str | None,
    document_type: str | None,
) -> str:
    hints = []
    if file_name:
        hints.append(f"File name: {file_name}")
    if document_type:
        hints.append(f"Document type hint: {document_type}")
    hints_text = "\n".join(hints)
    return (
        "You are extracting structured invoice data. Return JSON only.\n"
        "Extract invoice header fields in GBP and line items.\n"
        "Fields: supplier_key, invoice_number, invoice_date (YYYY-MM-DD), "
        "due_date (YYYY-MM-DD or null), currency, net_total_gbp, vat_total_gbp, "
        "gross_total_gbp, is_credit_note, extraction_confidence, "
        "lines[].\n"
        "Line item fields: line_description, quantity, uom, unit_price_gbp, "
        "line_total_gbp, vat_rate.\n"
        f"{hints_text}\n\n"
        f"Document text:\n{document_text}"
    )


def _build_llm_repair_prompt(raw: str, error: str) -> str:
    return (
        "Fix the JSON to match the invoice extraction schema. "
        "Return JSON only, with the same required fields. "
        f"Error: {error}\n\n"
        f"Raw JSON:\n{raw}"
    )


def _to_float(value: Any) -> float:
    if value is None:
        raise ValueError("Missing required numeric value")
    return float(value)


def _optional_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _coerce_confidence(value: Any) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, confidence))


def _hash_string(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
