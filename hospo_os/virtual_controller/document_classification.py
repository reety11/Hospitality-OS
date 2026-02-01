from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hospo_os.config.loader import resolve_schema
from hospo_os.llm.gemini import LlmClient, LlmClientError
from hospo_os.llm.validator import LlmValidationError, validate_with_repair

DOCUMENT_TYPE_INVOICE = "invoice"
DOCUMENT_TYPE_CREDIT_NOTE = "credit_note"
DOCUMENT_TYPE_STATEMENT = "supplier_statement"
DOCUMENT_TYPE_OTHER = "other"

DOCUMENT_TYPES = (
    DOCUMENT_TYPE_INVOICE,
    DOCUMENT_TYPE_CREDIT_NOTE,
    DOCUMENT_TYPE_STATEMENT,
    DOCUMENT_TYPE_OTHER,
)

SCHEMA_PATH = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "schemas"
    / "virtual_controller_document_classification.schema.json"
)


@dataclass(frozen=True)
class DocumentClassificationResult:
    document_type: str
    confidence: float
    method: str
    signals: tuple[str, ...] = ()


@dataclass(frozen=True)
class DocumentTypeModelAdapter:
    llm_client: LlmClient
    schema: dict[str, Any] | None = None
    max_output_tokens: int = 300
    max_json_repair_attempts: int = 2

    def classify(
        self,
        *,
        file_name: str | None,
        text: str | None,
        baseline: DocumentClassificationResult | None = None,
    ) -> DocumentClassificationResult | None:
        schema = self.schema or load_document_classification_schema()
        prompt = _build_llm_prompt(file_name=file_name, text=text, baseline=baseline)

        def call_llm(prompt_text: str) -> str:
            response = self.llm_client.generate(
                prompt_text, max_output_tokens=self.max_output_tokens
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
        document_type = _normalize_document_type(payload.get("document_type"))
        if document_type not in DOCUMENT_TYPES:
            return None
        confidence = _coerce_confidence(payload.get("confidence"))
        reason = _optional_text(payload.get("reason"))
        return DocumentClassificationResult(
            document_type=document_type,
            confidence=confidence,
            method="llm",
            signals=(reason,) if reason else (),
        )


class DocumentTypeClassifier:
    def __init__(
        self,
        *,
        model_adapter: DocumentTypeModelAdapter | None = None,
        enable_model: bool = False,
        model_min_confidence: float = 0.7,
    ) -> None:
        self._model_adapter = model_adapter
        self._enable_model = enable_model
        self._model_min_confidence = model_min_confidence

    def classify(self, *, file_name: str | None, text: str | None) -> DocumentClassificationResult:
        deterministic = classify_document_deterministic(file_name=file_name, text=text)
        if not self._enable_model or self._model_adapter is None:
            return deterministic
        if deterministic.confidence >= self._model_min_confidence:
            return deterministic
        llm_result = self._model_adapter.classify(
            file_name=file_name,
            text=text,
            baseline=deterministic,
        )
        if llm_result is None:
            return deterministic
        if llm_result.confidence < deterministic.confidence:
            return deterministic
        return llm_result


def classify_document_deterministic(
    *,
    file_name: str | None,
    text: str | None,
) -> DocumentClassificationResult:
    normalized_name = _normalize_text(file_name)
    normalized_text = _normalize_text(text)
    scores = {
        DOCUMENT_TYPE_INVOICE: 0.0,
        DOCUMENT_TYPE_CREDIT_NOTE: 0.0,
        DOCUMENT_TYPE_STATEMENT: 0.0,
        DOCUMENT_TYPE_OTHER: 0.0,
    }
    signals: list[str] = []

    _apply_filename_hints(normalized_name, scores, signals)
    _apply_keyword_hints(normalized_text, scores, signals)
    _apply_totals_hints(normalized_text, scores, signals)

    best_type = DOCUMENT_TYPE_OTHER
    best_score = 0.0
    for doc_type, score in scores.items():
        if score > best_score:
            best_score = score
            best_type = doc_type

    if best_score == 0.0:
        return DocumentClassificationResult(
            document_type=DOCUMENT_TYPE_OTHER,
            confidence=0.2,
            method="deterministic",
            signals=tuple(signals),
        )

    confidence = min(1.0, 0.35 + best_score)
    return DocumentClassificationResult(
        document_type=best_type,
        confidence=confidence,
        method="deterministic",
        signals=tuple(signals),
    )


def build_document_text(
    *,
    subject: str | None,
    text_body: str | None,
    html_body: str | None,
) -> str | None:
    cleaned_parts: list[str] = []
    for part in (subject, text_body, _strip_html(html_body)):
        if part:
            cleaned = part.strip()
            if cleaned:
                cleaned_parts.append(cleaned)
    if not cleaned_parts:
        return None
    return "\n".join(cleaned_parts)


def load_document_classification_schema() -> dict[str, Any]:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return resolve_schema(schema, SCHEMA_PATH.parent)


def _apply_filename_hints(
    name: str,
    scores: dict[str, float],
    signals: list[str],
) -> None:
    if not name:
        return
    if "credit" in name and (
        "note" in name or re.search(r"(?:^|[^a-z0-9])cn(?:[^a-z0-9]|$)", name)
    ):
        scores[DOCUMENT_TYPE_CREDIT_NOTE] += 0.7
        signals.append("filename:credit_note")
    if "statement" in name or "stmt" in name:
        scores[DOCUMENT_TYPE_STATEMENT] += 0.7
        signals.append("filename:statement")
    if "invoice" in name or re.search(r"(?:^|[^a-z0-9])inv(?:[^a-z0-9]|$)", name):
        scores[DOCUMENT_TYPE_INVOICE] += 0.6
        signals.append("filename:invoice")


def _apply_keyword_hints(
    text: str,
    scores: dict[str, float],
    signals: list[str],
) -> None:
    if not text:
        return
    if "credit note" in text or "credit memo" in text or "credit advice" in text:
        scores[DOCUMENT_TYPE_CREDIT_NOTE] += 0.6
        signals.append("keyword:credit_note")
    if "refund" in text or "credited" in text:
        scores[DOCUMENT_TYPE_CREDIT_NOTE] += 0.2
        signals.append("keyword:credit")

    if "statement of account" in text or "account statement" in text:
        scores[DOCUMENT_TYPE_STATEMENT] += 0.6
        signals.append("keyword:statement")
    if "opening balance" in text or "closing balance" in text:
        scores[DOCUMENT_TYPE_STATEMENT] += 0.4
        signals.append("keyword:balance")
    if "balance brought forward" in text or "balance carried forward" in text:
        scores[DOCUMENT_TYPE_STATEMENT] += 0.4
        signals.append("keyword:balance_forward")

    if "tax invoice" in text or "invoice number" in text or "invoice no" in text:
        scores[DOCUMENT_TYPE_INVOICE] += 0.5
        signals.append("keyword:invoice")
    if "bill to" in text or "billed to" in text:
        scores[DOCUMENT_TYPE_INVOICE] += 0.2
        signals.append("keyword:bill_to")


def _apply_totals_hints(
    text: str,
    scores: dict[str, float],
    signals: list[str],
) -> None:
    if not text:
        return
    if _has_negative_total(text):
        scores[DOCUMENT_TYPE_CREDIT_NOTE] += 0.4
        signals.append("totals:negative")
    if _has_statement_totals(text):
        scores[DOCUMENT_TYPE_STATEMENT] += 0.3
        signals.append("totals:statement")
    if _has_invoice_totals(text):
        scores[DOCUMENT_TYPE_INVOICE] += 0.3
        signals.append("totals:invoice")


def _has_negative_total(text: str) -> bool:
    return bool(
        re.search(r"\btotal\b[^\n\r\d-]*[-(]\s*[£$€]?\s*\d", text)
        or re.search(r"\bcredit\b[^\n\r\d]*[£$€]?\s*\d", text)
    )


def _has_statement_totals(text: str) -> bool:
    return bool(
        re.search(r"\bopening balance\b", text)
        or re.search(r"\bclosing balance\b", text)
        or re.search(r"\bbalance (brought|carried) forward\b", text)
    )


def _has_invoice_totals(text: str) -> bool:
    return bool(
        re.search(r"\bsubtotal\b", text)
        or re.search(r"\bvat\b", text)
        or re.search(r"\btax\b", text)
        or re.search(r"\btotal due\b", text)
        or re.search(r"\bamount due\b", text)
    )


def _normalize_text(value: str | None) -> str:
    if not value:
        return ""
    lowered = value.lower()
    lowered = re.sub(r"\s+", " ", lowered)
    return lowered.strip()


def _strip_html(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = re.sub(r"<[^>]+>", " ", value)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip() or None


def _build_llm_prompt(
    *,
    file_name: str | None,
    text: str | None,
    baseline: DocumentClassificationResult | None,
) -> str:
    doc_types = ", ".join(DOCUMENT_TYPES)
    baseline_line = ""
    if baseline is not None:
        baseline_line = (
            "\nBaseline heuristic: "
            f"{baseline.document_type} (confidence {baseline.confidence:.2f})."
        )
    return (
        "Classify the document into one of: "
        f"{doc_types}.\n"
        "Return only JSON matching the schema with document_type, confidence (0-1), "
        "and optional reason.\n"
        f"Filename: {file_name or 'unknown'}\n"
        f"Text: {text or 'N/A'}"
        f"{baseline_line}"
    )


def _build_llm_repair_prompt(raw: str, error: str) -> str:
    return (
        "Fix the JSON to match the schema."
        " Return only valid JSON with document_type, confidence (0-1), optional reason.\n"
        f"Error: {error}\n"
        f"Raw: {raw}"
    )


def _normalize_document_type(value: Any) -> str:
    if value is None:
        return DOCUMENT_TYPE_OTHER
    if isinstance(value, str):
        cleaned = value.strip().lower()
        if cleaned in DOCUMENT_TYPES:
            return cleaned
    return DOCUMENT_TYPE_OTHER


def _coerce_confidence(value: Any) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        return 0.0
    if confidence < 0:
        return 0.0
    if confidence > 1:
        return 1.0
    return confidence


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    return str(value).strip() or None
