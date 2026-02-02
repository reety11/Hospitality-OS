from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from hospo_os.config.loader import resolve_schema
from hospo_os.event_log import EventLogEntry, EventLogStore
from hospo_os.llm.gemini import LlmClient, LlmClientError
from hospo_os.llm.validator import LlmValidationError, validate_with_repair
from hospo_os.org_memory.chunking import ExtractionError, extract_text_from_bytes
from hospo_os.storage import BigQueryAdapter
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES
from hospo_os.virtual_controller.document_classification import DOCUMENT_TYPE_STATEMENT
from hospo_os.virtual_controller.documents import VirtualControllerDocumentStore
from hospo_os.virtual_controller.schemas import EventEnvelope, StatementInvoiceRef

DEFAULT_PROCESSING_SOURCE = "virtual_controller"
DEFAULT_GEMINI_SOURCE = "gemini_statement_extract"
DEFAULT_HEURISTIC_SOURCE = "statement_text_parse"

SCHEMA_PATH = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "schemas"
    / "virtual_controller_statement_extract.schema.json"
)

_DATE_RE = re.compile(r"\b(?:\d{4}[/-]\d{1,2}[/-]\d{1,2}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\b")
_AMOUNT_RE = re.compile(r"[-+]?\d{1,3}(?:,\d{3})*(?:\.\d{2})?")
_STATUS_MAP = {
    "part paid": "PART PAID",
    "partial": "PART PAID",
    "unpaid": "UNPAID",
    "paid": "PAID",
    "overdue": "OVERDUE",
    "outstanding": "OUTSTANDING",
    "open": "OPEN",
    "settled": "SETTLED",
}


class SupplierStatementError(RuntimeError):
    pass


@dataclass(frozen=True)
class ExtractedStatementInvoiceRef:
    invoice_number: str
    invoice_date: str | None
    invoice_amount_gbp: float
    status_text: str | None = None
    line_id: str | None = None


@dataclass(frozen=True)
class ExtractedSupplierStatement:
    supplier_key: str
    extraction_confidence: float
    refs: tuple[ExtractedStatementInvoiceRef, ...]
    source_system: str
    source_record_id: str | None = None


@dataclass(frozen=True)
class StatementDocumentInput:
    tenant_id: str
    document_id: str
    gcs_uri: str
    file_name: str
    content_type: str
    document_bytes: bytes | None = None
    document_text: str | None = None


@dataclass(frozen=True)
class SupplierStatementOutcome:
    status: str
    statement_document_id: str
    ref_count: int
    event_id: str | None


@dataclass(frozen=True)
class GeminiStatementExtractor:
    llm_client: LlmClient
    schema: dict[str, Any] | None = None
    max_output_tokens: int = 700
    max_json_repair_attempts: int = 2

    def extract(
        self,
        *,
        document_text: str,
        file_name: str | None,
    ) -> ExtractedSupplierStatement | None:
        schema = self.schema or load_statement_extraction_schema()
        prompt = _build_llm_prompt(document_text=document_text, file_name=file_name)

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
        return _extracted_statement_from_payload(payload, source_system=DEFAULT_GEMINI_SOURCE)


class SupplierStatementParsingPipeline:
    def __init__(
        self,
        *,
        bq: BigQueryAdapter,
        document_store: VirtualControllerDocumentStore,
        event_store: EventLogStore | None = None,
        gemini: GeminiStatementExtractor | None = None,
    ) -> None:
        self._bq = bq
        self._document_store = document_store
        self._event_store = event_store
        self._gemini = gemini

    def extract(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        document_id: str,
        document_type: str | None,
        supplier_key: str | None = None,
        document_bytes: bytes | None = None,
        document_text: str | None = None,
        correlation_id: str | None = None,
        now: datetime | None = None,
    ) -> SupplierStatementOutcome:
        cleaned_tenant = tenant_id.strip()
        if not cleaned_tenant:
            raise SupplierStatementError("Missing tenant_id")
        cleaned_document = document_id.strip()
        if not cleaned_document:
            raise SupplierStatementError("Missing document_id")
        if document_type and document_type != DOCUMENT_TYPE_STATEMENT:
            return SupplierStatementOutcome(
                status="skipped",
                statement_document_id=cleaned_document,
                ref_count=0,
                event_id=None,
            )

        record = self._document_store.get(cleaned_tenant, cleaned_document)
        timestamp = now or datetime.now(timezone.utc)
        input_payload = StatementDocumentInput(
            tenant_id=cleaned_tenant,
            document_id=cleaned_document,
            gcs_uri=record.gcs_uri,
            file_name=record.file_name,
            content_type=record.content_type,
            document_bytes=document_bytes,
            document_text=document_text,
        )

        text = document_text or _extract_text(input_payload, document_bytes)
        extraction_status = "no_text" if not text else "no_refs"
        statement = None
        if text:
            statement = _parse_statement_text(text, supplier_key)
            if statement is None and self._gemini is not None:
                statement = self._gemini.extract(
                    document_text=text,
                    file_name=record.file_name,
                )

        if statement is not None:
            extraction_status = "processed"

        refs = _dedupe_refs(statement.refs) if statement else ()
        resolved_supplier = _resolve_supplier_key(supplier_key, statement)
        if refs:
            dataset = self._bq.dataset_for_tenant(cleaned_tenant)
            self._write_statement_refs(
                dataset=dataset,
                tenant_id=cleaned_tenant,
                statement_document_id=cleaned_document,
                supplier_key=resolved_supplier,
                refs=refs,
                evidence_gcs_uri=record.gcs_uri,
            )

        confidence = statement.extraction_confidence if statement else 0.0
        envelope = _build_statement_processed_event(
            tenant_id=cleaned_tenant,
            site_id=site_id,
            document_id=cleaned_document,
            supplier_key=resolved_supplier,
            ref_count=len(refs),
            confidence=confidence,
            extraction_status=extraction_status,
            correlation_id=correlation_id,
            occurred_at=timestamp,
            received_at=timestamp,
        )
        self._record_event(envelope)

        return SupplierStatementOutcome(
            status=extraction_status,
            statement_document_id=cleaned_document,
            ref_count=len(refs),
            event_id=envelope.event_id,
        )

    def _write_statement_refs(
        self,
        *,
        dataset: str,
        tenant_id: str,
        statement_document_id: str,
        supplier_key: str,
        refs: Iterable[ExtractedStatementInvoiceRef],
        evidence_gcs_uri: str,
    ) -> None:
        table = VIRTUAL_CONTROLLER_TABLES["supplier_statement_refs"]
        for index, ref in enumerate(refs, start=1):
            statement_line_id = ref.line_id or build_statement_line_id(
                statement_document_id=statement_document_id,
                index=index,
                invoice_number=ref.invoice_number,
                invoice_date=ref.invoice_date,
                invoice_amount_gbp=ref.invoice_amount_gbp,
                status_text=ref.status_text,
            )
            record = StatementInvoiceRef(
                tenant_id=tenant_id,
                statement_document_id=statement_document_id,
                statement_line_id=statement_line_id,
                supplier_key=supplier_key,
                invoice_number=ref.invoice_number,
                invoice_date=ref.invoice_date,
                invoice_amount_gbp=ref.invoice_amount_gbp,
                status_text=ref.status_text,
                evidence_gcs_uri=evidence_gcs_uri,
            )
            row = record.model_dump(mode="json", exclude_none=True)
            row["statement_line_id"] = statement_line_id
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


def load_statement_extraction_schema() -> dict[str, Any]:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return resolve_schema(schema, SCHEMA_PATH.parent)


def build_statement_line_id(
    *,
    statement_document_id: str,
    index: int,
    invoice_number: str,
    invoice_date: str | None,
    invoice_amount_gbp: float,
    status_text: str | None,
) -> str:
    seed = "|".join(
        (
            statement_document_id,
            str(index),
            invoice_number,
            invoice_date or "",
            f"{invoice_amount_gbp:.2f}",
            status_text or "",
        )
    )
    return f"stmt_line_{_hash_string(seed)}"


def _extract_text(document: StatementDocumentInput, document_bytes: bytes | None) -> str | None:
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


def _parse_statement_text(text: str, supplier_key: str | None) -> ExtractedSupplierStatement | None:
    cleaned = text.strip()
    if not cleaned:
        return None

    refs: list[ExtractedStatementInvoiceRef] = []
    for line in cleaned.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        date_match = _DATE_RE.search(stripped)
        if not date_match:
            continue
        after_date = stripped[date_match.end() :]
        amount_match = _AMOUNT_RE.search(after_date)
        if not amount_match:
            continue
        amount_text = amount_match.group(0)
        amount = _parse_amount(amount_text)
        if amount is None:
            continue
        invoice_number = _extract_invoice_number(stripped[: date_match.start()])
        if not invoice_number:
            continue
        invoice_date = _normalize_date(date_match.group(0))
        status_text = _normalize_status_text(after_date[amount_match.end() :])
        refs.append(
            ExtractedStatementInvoiceRef(
                invoice_number=invoice_number,
                invoice_date=invoice_date,
                invoice_amount_gbp=amount,
                status_text=status_text,
            )
        )

    if not refs:
        return None

    resolved_supplier = (supplier_key or "").strip() or "unknown_supplier"
    return ExtractedSupplierStatement(
        supplier_key=resolved_supplier,
        extraction_confidence=0.6,
        refs=tuple(refs),
        source_system=DEFAULT_HEURISTIC_SOURCE,
    )


def _extract_invoice_number(text: str) -> str | None:
    cleaned = text.strip()
    if not cleaned:
        return None
    tokens = [token.strip() for token in re.split(r"\s+", cleaned) if token.strip()]
    for token in reversed(tokens):
        stripped = re.sub(r"[,:]", "", token)
        stripped = stripped.lstrip("#")
        lower = stripped.lower()
        if lower in {"invoice", "inv", "inv.", "reference", "ref", "ref."}:
            continue
        if re.search(r"[A-Za-z0-9]", stripped):
            return stripped
    return None


def _normalize_date(raw: str) -> str | None:
    for fmt in (
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%m/%d/%Y",
        "%m-%d-%Y",
        "%d/%m/%y",
        "%d-%m-%y",
        "%m/%d/%y",
        "%m-%d-%y",
    ):
        try:
            parsed = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        return parsed.date().isoformat()
    return None


def _parse_amount(raw: str) -> float | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    cleaned = cleaned.replace(",", "")
    cleaned = cleaned.replace("£", "").replace("$", "")
    if cleaned in {"-", "+"}:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _normalize_status_text(raw: str) -> str | None:
    cleaned = raw.strip().lower()
    if not cleaned:
        return None
    for key in sorted(_STATUS_MAP.keys(), key=len, reverse=True):
        if key in cleaned:
            return _STATUS_MAP[key]
    return None


def _dedupe_refs(
    refs: Iterable[ExtractedStatementInvoiceRef],
) -> tuple[ExtractedStatementInvoiceRef, ...]:
    seen: set[tuple[str, str | None, float, str | None]] = set()
    unique: list[ExtractedStatementInvoiceRef] = []
    for ref in refs:
        key = (ref.invoice_number, ref.invoice_date, ref.invoice_amount_gbp, ref.status_text)
        if key in seen:
            continue
        seen.add(key)
        unique.append(ref)
    return tuple(unique)


def _resolve_supplier_key(
    supplier_key: str | None,
    statement: ExtractedSupplierStatement | None,
) -> str:
    resolved = (supplier_key or "").strip()
    if resolved:
        return resolved
    if statement and statement.supplier_key:
        return statement.supplier_key
    return "unknown_supplier"


def _build_statement_processed_event(
    *,
    tenant_id: str,
    site_id: str | None,
    document_id: str,
    supplier_key: str,
    ref_count: int,
    confidence: float,
    extraction_status: str,
    correlation_id: str | None,
    occurred_at: datetime,
    received_at: datetime,
) -> EventEnvelope:
    idempotency_key = f"{tenant_id}|{document_id}|supplier_statement.processed"
    payload = {
        "statement_document_id": document_id,
        "supplier_key": supplier_key,
        "invoice_ref_count": ref_count,
        "extraction_confidence": confidence,
        "extraction_status": extraction_status,
        "excluded_from_spend": True,
        "document_type": DOCUMENT_TYPE_STATEMENT,
    }
    return EventEnvelope(
        event_id=f"evt_{_hash_string(idempotency_key)}",
        event_type="supplier_statement.processed",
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


def _build_llm_prompt(*, document_text: str, file_name: str | None) -> str:
    hints = []
    if file_name:
        hints.append(f"File name: {file_name}")
    hints_text = "\n".join(hints)
    return (
        "You are extracting supplier statement invoice references. Return JSON only.\n"
        "Extract supplier_key and list of invoices referenced in the statement.\n"
        "Fields: supplier_key, extraction_confidence (0-1), invoices[].\n"
        "Invoice fields: invoice_number, invoice_date (YYYY-MM-DD or null), "
        "invoice_amount_gbp, status_text (PAID/UNPAID/OPEN if present).\n"
        f"{hints_text}\n\n"
        f"Statement text:\n{document_text}"
    )


def _build_llm_repair_prompt(raw: str, error: str) -> str:
    return (
        "Fix the JSON to match the supplier statement extraction schema. "
        "Return JSON only, with the same required fields. "
        f"Error: {error}\n\n"
        f"Raw JSON:\n{raw}"
    )


def _extracted_statement_from_payload(
    payload: dict[str, Any],
    *,
    source_system: str,
) -> ExtractedSupplierStatement:
    supplier_key = str(payload.get("supplier_key") or "").strip()
    confidence = _coerce_confidence(payload.get("extraction_confidence"))
    invoices_payload = payload.get("invoices") or []
    refs: list[ExtractedStatementInvoiceRef] = []
    for raw in invoices_payload:
        if not isinstance(raw, dict):
            continue
        invoice_number = str(raw.get("invoice_number") or "").strip()
        if not invoice_number:
            continue
        amount = _optional_float(raw.get("invoice_amount_gbp"))
        if amount is None:
            continue
        invoice_date = _optional_text(raw.get("invoice_date"))
        status_text = _normalize_status_text(str(raw.get("status_text") or ""))
        refs.append(
            ExtractedStatementInvoiceRef(
                invoice_number=invoice_number,
                invoice_date=invoice_date,
                invoice_amount_gbp=amount,
                status_text=status_text,
            )
        )
    return ExtractedSupplierStatement(
        supplier_key=supplier_key,
        extraction_confidence=confidence,
        refs=tuple(refs),
        source_system=source_system,
        source_record_id=None,
    )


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


__all__ = [
    "ExtractedStatementInvoiceRef",
    "ExtractedSupplierStatement",
    "GeminiStatementExtractor",
    "SupplierStatementOutcome",
    "SupplierStatementParsingPipeline",
]
